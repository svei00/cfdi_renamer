#!/usr/bin/env python3
"""
CFDI PDF/XML Renamer
Renames Mexican payroll PDF and XML files based on RFC and payment date.

Naming convention (month-anchored, auto-detected from the XML):
    RFC-YYYY-MM[-<suffix>].extension

The period suffix is derived from nomina12:Receptor/@PeriodicidadPago
(the SAT c_PeriodicidadPago catalog) and the day of FechaPago:

    04 Quincenal  -> Q1 (day 1-15) / Q2 (day 16-31)
    02 Semanal    -> S1..S5         ceil(day/7)
    03 Catorcenal -> C1..C3         ceil(day/14)
    10 Decenal    -> D1..D3         ceil(day/10)
    01 Diario     -> J01..J31       day of month (J = Jornal)
    05 Mensual    -> (no suffix)    RFC-YYYY-MM
    06 Bimestral  -> B              RFC-YYYY-MM-B
    99 / unknown  -> falls back to Q1/Q2 by day, logs a warning

The SAT does NOT define a period suffix for extraordinary payrolls
(TipoNomina = "E": aguinaldo, PTU, finiquito...). The SAT guide says an
extraordinary payroll must use PeriodicidadPago = "99" (Otra periodicidad),
which has no week/quincena rule. So we name extraordinary payrolls by WHAT
they pay, using the perception key (TipoPercepcion):

    clave 002 (Aguinaldo)          -> AG    RFC-YYYY-MM-AG
    clave 003 (PTU)                -> PTU   RFC-YYYY-MM-PTU
    clave 023 / 022 (finiquito)    -> FIN   RFC-YYYY-MM-FIN
    any other extraordinary        -> EX    RFC-YYYY-MM-EX

Month still comes from FechaFinalPago (fallback FechaPago), same anchor rule.
"""

import os
import re
import sys
import json
import math
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime
from tkinter import Tk, Button, Label, filedialog, messagebox, Text, Scrollbar, Frame
from tkinter import ttk
import tkinter as tk

# SAT c_PeriodicidadPago code -> internal period type
PERIODICIDAD = {
    '01': 'diario',
    '02': 'semanal',
    '03': 'catorcenal',
    '04': 'quincenal',
    '05': 'mensual',
    '06': 'bimestral',
    '10': 'decenal',
}

# Regex fragment matching any suffix this app produces (used for idempotency).
# Keep in sync with determine_suffix(): every suffix it can return must be here,
# or a second run would not recognize its own files as already renamed.
SUFFIX_RE = r'(Q[12]|S[1-5]|C[1-3]|D[1-3]|J\d{2}|B|AG|PTU|FIN|EX)'

# Extraordinary payroll: SAT c_TipoPercepcion key -> filename suffix.
# Order matters: the first key found in the receipt wins.
EXTRA_PERCEPCION_SUFFIX = [
    ('002', 'AG'),    # Gratificación Anual (Aguinaldo)
    ('003', 'PTU'),   # Participación de los Trabajadores en las Utilidades
    ('023', 'FIN'),   # Pagos por separación (finiquito / liquidación)
    ('022', 'FIN'),   # Prima por antigüedad (normalmente va en el finiquito)
]
EXTRA_FALLBACK_SUFFIX = 'EX'  # Other extraordinary payroll with no known concept


def get_config_path():
    """Per-user config file, robust whether run as script or frozen exe."""
    base = os.environ.get('APPDATA') or str(Path.home())
    cfg_dir = Path(base) / 'CFDI_Renamer'
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / 'config.json'


def load_config():
    try:
        with open(get_config_path(), 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(get_config_path(), 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def log_crash(context, exc):
    """
    Write the full error to a text file next to config.json.
    This app runs windowed (no console window), so without this,
    an unexpected error is invisible - it just looks like a click
    that did nothing. This makes every failure diagnosable.
    """
    try:
        crash_path = get_config_path().parent / 'last_error.txt'
        with open(crash_path, 'w', encoding='utf-8') as f:
            f.write(f"=== {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - {context} ===\n")
            f.write(traceback.format_exc())
        return crash_path
    except Exception:
        return None


class CFDIRenamer:
    def __init__(self):
        self.log_entries = []
        self.stats = {
            'total_checked': 0,
            'renamed': 0,
            'skipped_correct': 0,
            'warnings': 0,
            'errors': 0
        }

    def is_already_renamed(self, filename):
        """Check if file already follows RFC-YYYY-MM[-suffix] pattern"""
        pattern = r'^[A-Z&Ñ]{3,4}\d{6}[A-Z0-9]{3}-\d{4}-\d{2}(-' + SUFFIX_RE + r')?\.(pdf|xml)$'
        return bool(re.match(pattern, filename, re.IGNORECASE))

    def extract_data(self, xml_path):
        """Extract RFC, FechaPago and PeriodicidadPago from a CFDI nomina XML."""
        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()

            namespaces = {
                'cfdi': 'http://www.sat.gob.mx/cfd/4',
                'nomina12': 'http://www.sat.gob.mx/nomina12'
            }

            rfc = None
            receptor = root.find('.//cfdi:Receptor', namespaces)
            if receptor is not None:
                rfc = receptor.get('Rfc')

            fecha_pago = None
            fecha_final = None
            nomina = root.find('.//nomina12:Nomina', namespaces)
            if nomina is not None:
                fecha_pago = nomina.get('FechaPago')
                fecha_final = nomina.get('FechaFinalPago')

            # PeriodicidadPago lives on the nomina12:Receptor node
            periodicidad_code = None
            nom_receptor = root.find('.//nomina12:Receptor', namespaces)
            if nom_receptor is not None:
                periodicidad_code = nom_receptor.get('PeriodicidadPago')

            # TipoNomina (O = ordinaria, E = extraordinaria) lives on
            # nomina12:Nomina. Extraordinary payrolls (aguinaldo, PTU,
            # finiquito) are detected with it.
            tipo_nomina = nomina.get('TipoNomina') if nomina is not None else None

            # SAT perception type (c_TipoPercepcion) tells us WHAT an
            # extraordinary payroll pays: 002 = aguinaldo, 003 = PTU,
            # 023 = separación... It lives in the TipoPercepcion attribute.
            # Do NOT use Clave: that is the payroll system's internal
            # concept key (e.g. CONTPAQi uses 024 for Aguinaldo), not the
            # SAT catalog code, and it differs per company.
            claves_percepcion = [
                percepcion.get('TipoPercepcion')
                for percepcion in root.findall('.//nomina12:Percepcion', namespaces)
                if percepcion.get('TipoPercepcion')
            ]

            if not rfc:
                return None, "RFC not found in XML"
            if not fecha_pago:
                return None, "FechaPago not found in XML"

            # Anchor month/day on the period covered (FechaFinalPago = devengado,
            # the unified accountant criterion). Fall back to FechaPago if absent.
            anchor = fecha_final or fecha_pago

            return {
                'rfc': rfc,
                'fecha_pago': fecha_pago,
                'fecha_final': fecha_final,
                'anchor': anchor,
                'periodicidad_code': periodicidad_code,
                'periodicidad': PERIODICIDAD.get(periodicidad_code),
                'tipo_nomina': tipo_nomina,
                'claves_percepcion': claves_percepcion,
            }, None

        except ET.ParseError as e:
            return None, f"XML parse error: {str(e)}"
        except Exception as e:
            return None, f"Error reading XML: {str(e)}"

    def is_extraordinary(self, tipo_nomina, periodicidad_code):
        """
        True when the CFDI is an extraordinary payroll.
        SAT marks it with TipoNomina = 'E'; the guide also requires
        PeriodicidadPago = '99' (Otra periodicidad). We accept either signal
        because some payroll systems only fill one of them right.
        """
        return tipo_nomina == 'E' or periodicidad_code == '99'

    def determine_suffix(self, anchor_date, periodicidad, extraordinary=False, claves_percepcion=None):
        """
        Return (suffix, warning) for the given anchor date and period type.
        suffix may be '' (monthly). warning is None unless we had to fall back.

        For extraordinary payrolls there is no week/quincena rule: the suffix
        comes from the perception key (aguinaldo -> AG, PTU -> PTU...).
        """
        try:
            day = datetime.strptime(anchor_date, '%Y-%m-%d').day
        except Exception:
            return None, None

        if extraordinary:
            claves = set(claves_percepcion or [])
            for clave, suffix in EXTRA_PERCEPCION_SUFFIX:
                if clave in claves:
                    return suffix, None
            return EXTRA_FALLBACK_SUFFIX, 'extraordinary payroll without a known concept, named with generic suffix (EX)'

        if periodicidad == 'quincenal':
            return ('Q1' if 1 <= day <= 15 else 'Q2'), None
        if periodicidad == 'semanal':
            return f'S{math.ceil(day / 7)}', None
        if periodicidad == 'catorcenal':
            return f'C{math.ceil(day / 14)}', None
        if periodicidad == 'decenal':
            return f'D{math.ceil(day / 10)}', None
        if periodicidad == 'diario':
            return f'J{day:02d}', None
        if periodicidad == 'mensual':
            return '', None
        if periodicidad == 'bimestral':
            return 'B', None

        # Unknown / missing periodicity: fall back to quincena by day, warn.
        fallback = 'Q1' if 1 <= day <= 15 else 'Q2'
        return fallback, 'periodicity unknown, defaulted to quincena (Q#)'

    def generate_new_filename(self, data, extension):
        """Generate new filename: RFC-YYYY-MM[-suffix].extension"""
        try:
            date_obj = datetime.strptime(data['anchor'], '%Y-%m-%d')
            year = date_obj.strftime('%Y')
            month = date_obj.strftime('%m')
            suffix, warning = self.determine_suffix(
                data['anchor'],
                data['periodicidad'],
                extraordinary=self.is_extraordinary(data.get('tipo_nomina'), data.get('periodicidad_code')),
                claves_percepcion=data.get('claves_percepcion'),
            )

            if suffix is None:
                return None, None

            stem = f"{data['rfc']}-{year}-{month}"
            if suffix:
                stem += f"-{suffix}"
            return f"{stem}.{extension}", warning
        except Exception:
            return None, None

    @staticmethod
    def receipt_status(folder, group):
        """
        Classify one receipt group (its PDF/XML entries from the log).

        'pending'  = every new name exists and no old name exists -> safe to revert.
        'done'     = every old name exists and no new name exists -> already reverted.
        'conflict' = anything mixed (a file is missing, or an old name is taken).
        """
        news = [(folder / new).exists() for _, new in group]
        olds = [(folder / old).exists() for old, _ in group]
        if all(news) and not any(olds):
            return 'pending'
        if all(olds) and not any(news):
            return 'done'
        return 'conflict'

    def count_pending_pairs(self, folder_path, pairs):
        """Count files inside receipt groups that can be reverted safely."""
        folder = Path(folder_path)
        total = 0
        for group in self.group_pairs_by_receipt(pairs):
            if self.receipt_status(folder, group) == 'pending':
                total += len(group)
        return total

    def find_revertable_log(self, folder_path):
        """
        Find the newest rename_log_*.txt that still has a complete receipt
        to undo. Returns (log_path, pairs) with ALL pairs of that log, so
        the revert can check and move each PDF/XML receipt together.
        Already reverted logs are skipped. Returns (None, []) if none.
        """
        folder = Path(folder_path)
        logs = sorted(folder.glob('rename_log_*.txt'), reverse=True)
        for log_path in logs:
            pairs = self.read_rename_pairs(log_path)
            if self.count_pending_pairs(folder, pairs) > 0:
                return log_path, pairs
        return None, []

    def read_rename_pairs(self, log_path):
        """
        Parse a rename log and return the pairs (old_name, new_name) in
        the order they were renamed. Each line looks like:
            ✓ RENAMED: old.pdf → new.pdf
        Only lines with that exact shape are used; anything else is ignored.
        """
        pairs = []
        try:
            with open(log_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line.startswith('✓ RENAMED:') or ' → ' not in line:
                        continue
                    rest = line.split('✓ RENAMED:', 1)[1].strip()
                    old_name, new_name = rest.split(' → ', 1)
                    old_name, new_name = old_name.strip(), new_name.strip()
                    if old_name and new_name:
                        pairs.append((old_name, new_name))
        except Exception:
            return []
        return pairs

    @staticmethod
    def group_pairs_by_receipt(pairs):
        """
        Group log entries into receipts by their original base name.
        The PDF and XML of one receipt always share the original stem,
        so they are reverted together or not at all. This avoids leaving
        a PDF with its old name next to an XML with the new name.
        """
        groups = {}
        for old_name, new_name in pairs:
            key = Path(old_name).stem
            groups.setdefault(key, []).append((old_name, new_name))
        return list(groups.values())

    def revert_last(self, folder_path):
        """
        Undo the most recent rename session in the folder that still has
        files to restore.

        Safety rules:
        - Works from the rename_log_*.txt, the only record of old names.
        - Groups PDF and XML per receipt and reverts each group together.
        - Never overwrites: if an original name is already taken, or a
          renamed file is missing, the whole receipt is skipped with a warning.
        - If one file of a receipt fails mid-way, the files already moved
          in that receipt are moved back to their new names (rollback).
        - Skips logs whose files were already reverted.
        """
        folder = Path(folder_path)
        log_entries = [f"=== CFDI Revert Log - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ==="]
        log_entries.append(f"Folder: {folder_path}")
        log_entries.append("")

        stats = {'reverted': 0, 'warnings': 0, 'errors': 0}
        all_logs = sorted(folder.glob('rename_log_*.txt'))
        source_log, pairs = self.find_revertable_log(folder)

        if source_log is None:
            if not all_logs:
                log_entries.append("⚠ WARNING: No rename_log_*.txt found in this folder. Nothing to revert.")
            else:
                log_entries.append("⚠ WARNING: Every rename log in this folder is already reverted (or its renamed files are gone). Nothing to revert.")
            log_entries.append("")
            log_entries.append(f"Reverted: 0 files · Warnings: 1")
            return '\n'.join(log_entries)

        log_entries.append(f"Source log: {source_log.name}")
        log_entries.append("")

        # Reverse order: the last receipt renamed is the first one restored.
        for group in reversed(self.group_pairs_by_receipt(pairs)):
            status = self.receipt_status(folder, group)
            if status == 'done':
                # This receipt was already reverted in an earlier click.
                continue
            # The whole receipt must be reverted or none of it.
            if status == 'conflict':
                for old_name, new_name in group:
                    if not (folder / new_name).exists():
                        log_entries.append(f"⚠ WARNING: {new_name} - Renamed file not found, skipped")
                        stats['warnings'] += 1
                    if (folder / old_name).exists():
                        log_entries.append(f"⚠ WARNING: {new_name} - Original name {old_name} already exists, skipped")
                        stats['warnings'] += 1
                continue

            # Move the receipt files; roll back this receipt on failure.
            moved = []
            try:
                for old_name, new_name in group:
                    (folder / new_name).rename(folder / old_name)
                    moved.append((old_name, new_name))
                for old_name, new_name in group:
                    log_entries.append(f"✓ REVERTED: {new_name} → {old_name}")
                    stats['reverted'] += 1
            except Exception as e:
                for old_name, new_name in reversed(moved):
                    try:
                        (folder / old_name).rename(folder / new_name)
                    except Exception:
                        pass
                log_entries.append(f"❌ ERROR: Failed to revert receipt - {str(e)} (partial changes rolled back)")
                stats['errors'] += 1

        log_entries.append("")
        log_entries.append("=== SUMMARY ===")
        log_entries.append(f"Reverted: {stats['reverted']} files")
        log_entries.append(f"Warnings: {stats['warnings']}")
        log_entries.append(f"Errors: {stats['errors']}")

        revert_log_path = folder / f"revert_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        try:
            with open(revert_log_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(log_entries))
            log_entries.append("")
            log_entries.append(f"📄 Revert log saved to: {revert_log_path.name}")
        except Exception as e:
            log_entries.append(f"⚠ Could not save revert log file: {str(e)}")

        return '\n'.join(log_entries)

    def process_folder(self, folder_path):
        """Process all PDF/XML pairs in the folder"""
        self.log_entries = []
        self.stats = {
            'total_checked': 0,
            'renamed': 0,
            'skipped_correct': 0,
            'warnings': 0,
            'errors': 0
        }

        folder = Path(folder_path)

        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.log_entries.append(f"=== CFDI Renaming Log - {timestamp} ===")
        self.log_entries.append(f"Folder: {folder_path}")
        self.log_entries.append("")

        pdf_files = list(folder.glob('*.pdf'))

        for pdf_file in pdf_files:
            self.stats['total_checked'] += 1
            base_name = pdf_file.stem

            if self.is_already_renamed(pdf_file.name):
                self.log_entries.append(f"⏭ SKIPPED: {pdf_file.name} (Already correctly named)")
                self.stats['skipped_correct'] += 1
                continue

            xml_file = folder / f"{base_name}.xml"

            if not xml_file.exists():
                self.log_entries.append(f"⚠ WARNING: {pdf_file.name} - No matching XML found")
                self.stats['warnings'] += 1
                continue

            if self.is_already_renamed(xml_file.name):
                self.log_entries.append(f"⏭ SKIPPED: {xml_file.name} (Already correctly named)")
                self.stats['skipped_correct'] += 1
                continue

            data, error = self.extract_data(xml_file)

            if error:
                self.log_entries.append(f"❌ ERROR: {xml_file.name} - {error}")
                self.stats['errors'] += 1
                continue

            new_pdf_name, warning = self.generate_new_filename(data, 'pdf')
            new_xml_name, _ = self.generate_new_filename(data, 'xml')

            if not new_pdf_name or not new_xml_name:
                self.log_entries.append(f"❌ ERROR: {base_name} - Could not generate new filename")
                self.stats['errors'] += 1
                continue

            if warning:
                self.log_entries.append(f"⚠ WARNING: {xml_file.name} - {warning}")
                self.stats['warnings'] += 1

            new_pdf_path = folder / new_pdf_name
            new_xml_path = folder / new_xml_name

            if new_pdf_path.exists() and new_pdf_path != pdf_file:
                self.log_entries.append(f"⚠ WARNING: {pdf_file.name} - Target {new_pdf_name} already exists")
                self.stats['warnings'] += 1
                continue

            if new_xml_path.exists() and new_xml_path != xml_file:
                self.log_entries.append(f"⚠ WARNING: {xml_file.name} - Target {new_xml_name} already exists")
                self.stats['warnings'] += 1
                continue

            try:
                pdf_file.rename(new_pdf_path)
                xml_file.rename(new_xml_path)
                self.log_entries.append(f"✓ RENAMED: {pdf_file.name} → {new_pdf_name}")
                self.log_entries.append(f"✓ RENAMED: {xml_file.name} → {new_xml_name}")
                self.stats['renamed'] += 2
            except Exception as e:
                self.log_entries.append(f"❌ ERROR: Failed to rename {base_name} - {str(e)}")
                self.stats['errors'] += 1

        self.log_entries.append("")
        self.log_entries.append("=== SUMMARY ===")
        self.log_entries.append(f"Total files checked: {self.stats['total_checked']}")
        self.log_entries.append(f"Successfully renamed: {self.stats['renamed']} files")
        self.log_entries.append(f"Already correct: {self.stats['skipped_correct']}")
        self.log_entries.append(f"Warnings: {self.stats['warnings']}")
        self.log_entries.append(f"Errors: {self.stats['errors']}")

        log_path = folder / f"rename_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        try:
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(self.log_entries))
            self.log_entries.append("")
            self.log_entries.append(f"📄 Log saved to: {log_path.name}")
        except Exception as e:
            self.log_entries.append(f"⚠ Could not save log file: {str(e)}")

        return '\n'.join(self.log_entries)


class RenamerGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("CFDI PDF/XML Renamer")
        self.apply_window_icon()
        self.root.geometry("800x600")
        # Floor below which the layout is no longer usable - the window
        # can be resized freely above this, but never shrinks past it.
        self.root.minsize(640, 480)
        self.renamer = CFDIRenamer()
        self.config = load_config()

        self.create_widgets()

        # Restore last-used folder if it still exists
        last = self.config.get('last_folder')
        if last and os.path.isdir(last):
            self.selected_folder = last
            self.folder_label.config(text=last, fg="black")
            self.process_button.config(state='normal')
            self.revert_button.config(state='normal')

    def apply_window_icon(self):
        """
        Show the app icon in the window title bar and taskbar.
        icon.ico sits next to the script (or inside the PyInstaller exe);
        if it is missing the app still runs with the default Tk icon.
        """
        base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
        ico_path = base / 'icon.ico'
        png_path = base / 'icon.png'
        try:
            if ico_path.exists():
                self.root.iconbitmap(str(ico_path))
        except Exception:
            pass
        try:
            if png_path.exists():
                self._icon_image = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, self._icon_image)
        except Exception:
            pass

    def create_widgets(self):
        title = Label(self.root, text="CFDI PDF/XML Renamer", font=("Arial", 16, "bold"))
        title.pack(pady=10)

        subtitle = Label(self.root, text="Rename payroll files to: RFC-YYYY-MM[-period]", font=("Arial", 10))
        subtitle.pack()

        folder_frame = Frame(self.root)
        folder_frame.pack(pady=20, padx=20, fill='x')

        # The path is shown IN FULL - never shortened or cut. This matters
        # for real Nextcloud paths where the client/company name lives
        # deep in the path, not just at the end.
        #
        # To fit a long path without breaking the window layout, the
        # label sits on its own row and WRAPS onto multiple lines instead
        # of demanding one very wide line. wraplength is recalculated on
        # every resize (see _on_folder_frame_resize) so it always matches
        # the current window width.
        self.folder_label = Label(folder_frame, text="No folder selected", fg="gray",
                                  anchor='w', justify='left')
        self.folder_label.pack(fill='x', padx=10)
        folder_frame.bind("<Configure>", self._on_folder_frame_resize)

        # The button lives on its own row right below the path, centered -
        # its position no longer depends on how long the path is.
        select_button = Button(folder_frame, text="Select Folder", command=self.select_folder,
                               bg="#4CAF50", fg="white", font=("Arial", 10, "bold"))
        select_button.pack(pady=(10, 0))

        self.process_button = Button(self.root, text="Process Files", command=self.process_files,
                                     bg="#2196F3", fg="white", font=("Arial", 12, "bold"),
                                     state='disabled', height=2)
        self.process_button.pack(pady=(10, 0))

        # Secondary, visible button: undo the most recent rename session
        # in the selected folder using its rename_log_*.txt.
        self.revert_button = Button(self.root, text="Revert Last Rename", command=self.revert_files,
                                    bg="#FF9800", fg="white", font=("Arial", 10, "bold"),
                                    state='disabled')
        self.revert_button.pack(pady=10)

        log_label = Label(self.root, text="Processing Log:", font=("Arial", 10, "bold"))
        log_label.pack(pady=(10, 5))

        log_frame = Frame(self.root)
        log_frame.pack(pady=10, padx=20, fill='both', expand=True)

        scrollbar = Scrollbar(log_frame)
        scrollbar.pack(side='right', fill='y')

        self.log_text = Text(log_frame, wrap='word', yscrollcommand=scrollbar.set,
                             font=("Consolas", 9))
        self.log_text.pack(side='left', fill='both', expand=True)
        scrollbar.config(command=self.log_text.yview)

        info = Label(self.root,
                     text="Auto-detected: Q1/Q2 quincena · S1-S5 semana · C1-C3 catorcena · D1-D3 decena · J## diario · monthly = no suffix · extraordinary: AG aguinaldo · PTU · FIN finiquito · EX other",
                     font=("Arial", 8), fg="gray")
        info.pack(pady=5)

        self.selected_folder = None

    def _on_folder_frame_resize(self, event):
        """
        Keep the path label wrapping at the current window width, so a
        long path always displays in full (on as many lines as it needs)
        instead of ever being cut or pushing the button out of view.
        """
        self.folder_label.config(wraplength=max(event.width - 20, 100))

    def select_folder(self):
        # Bring the main window to the front first. On Windows, opening a
        # native dialog from a window that lost focus (e.g. after the log
        # was updated) can make the dialog appear behind everything or
        # never get focus - it looks exactly like "the button did nothing".
        self.root.lift()
        self.root.focus_force()

        initial = self.selected_folder if self.selected_folder and os.path.isdir(self.selected_folder) else None

        try:
            folder = filedialog.askdirectory(
                title="Select folder with PDF and XML files",
                initialdir=initial,
                parent=self.root
            )
        except Exception as e:
            # Some accented folder names (Nómina, Año, etc. - common in
            # Nextcloud paths) can make Tk's initialdir choke. Retry once
            # with no initialdir instead of leaving the user stuck.
            log_crash("select_folder with initialdir", e)
            try:
                folder = filedialog.askdirectory(
                    title="Select folder with PDF and XML files",
                    parent=self.root
                )
            except Exception as e2:
                log_crash("select_folder fallback", e2)
                messagebox.showerror(
                    "CFDI Renamer - Error",
                    "Could not open the folder picker.\n\n"
                    f"{e2}\n\n"
                    "Details were saved to last_error.txt next to config.json "
                    "(%APPDATA%\\CFDI_Renamer\\)."
                )
                return

        if folder:
            self.selected_folder = folder
            self.folder_label.config(text=folder, fg="black")
            self.process_button.config(state='normal')
            self.revert_button.config(state='normal')
            self.config['last_folder'] = folder
            save_config(self.config)

    def revert_files(self):
        if not self.selected_folder:
            return

        log_file, pending_pairs = self.renamer.find_revertable_log(self.selected_folder)
        if log_file is None:
            messagebox.showinfo(
                "CFDI Renamer - Revert",
                "No pending rename to revert.\n\n"
                "There is no rename_log_*.txt with renamed files left in this folder."
            )
            return

        pending_count = self.renamer.count_pending_pairs(self.selected_folder, pending_pairs)
        confirm = messagebox.askyesno(
            "CFDI Renamer - Revert",
            f"Revert the rename session in:\n{log_file.name}\n\n"
            f"{pending_count} files will get their original names back.\n"
            "Existing files will never be overwritten. Continue?"
        )
        if not confirm:
            return

        self.log_text.delete(1.0, tk.END)
        self.log_text.insert(tk.END, "Reverting files...\n\n")
        self.root.update()

        try:
            result = self.renamer.revert_last(self.selected_folder)
        except Exception as e:
            log_crash("revert_files", e)
            messagebox.showerror(
                "CFDI Renamer - Error",
                "Something went wrong while reverting this folder.\n\n"
                f"{e}\n\n"
                "Details were saved to last_error.txt next to config.json "
                "(%APPDATA%\\CFDI_Renamer\\ )."
            )
            self.log_text.delete(1.0, tk.END)
            self.log_text.insert(tk.END, f"❌ ERROR: {e}\n\nSee last_error.txt for details.")
            return

        self.log_text.delete(1.0, tk.END)
        self.log_text.insert(tk.END, result)
        self.root.lift()

    def process_files(self):
        if not self.selected_folder:
            return

        self.log_text.delete(1.0, tk.END)
        self.log_text.insert(tk.END, "Processing files...\n\n")
        self.root.update()

        try:
            result = self.renamer.process_folder(self.selected_folder)
        except Exception as e:
            log_crash("process_files", e)
            messagebox.showerror(
                "CFDI Renamer - Error",
                "Something went wrong while processing this folder.\n\n"
                f"{e}\n\n"
                "Details were saved to last_error.txt next to config.json "
                "(%APPDATA%\\CFDI_Renamer\\). You can still pick a different "
                "folder and try again."
            )
            self.log_text.delete(1.0, tk.END)
            self.log_text.insert(tk.END, f"❌ ERROR: {e}\n\nSee last_error.txt for details.")
            return

        self.log_text.delete(1.0, tk.END)
        self.log_text.insert(tk.END, result)
        # Make sure the window (and the Select Folder button) keeps focus
        # after the log updates, so the user can immediately pick another folder.
        self.root.lift()


def main():
    root = Tk()
    app = RenamerGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
