"""
Dog Optimizer 3.0 - manutenção e otimização para Windows.

Funções reais:
  * Painel: CPU, memória, disco, processos, tempo ligado e informações do sistema
  * Otimizar jogo: barra de progresso até 100% e medição de memória antes e depois
  * Processos: lista em tempo real, prioridade, encerramento (com proteção a processos do sistema)
  * Limpeza: analisa o tamanho de cada cache antes de apagar, você escolhe o que limpar
  * Debloat: remove apps da Microsoft escolhidos por você, com status de instalado
  * Sistema: planos de energia, Modo de Jogo, inicialização e teste de latência
  * Registro: tudo que foi feito, com exportação para a Área de Trabalho

O app não desativa antivírus nem o Windows Defender e não altera o registro além das opções acima.

Dependências: customtkinter, psutil
"""

import ctypes
import json
import os
import platform
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

try:
    import psutil
except ImportError:
    psutil = None


APP_NAME = "Dog Optimizer"
VERSION = "3.0.0"

IS_WINDOWS = sys.platform.startswith("win")
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

# Paleta: preto profundo, roxo contido, cinzas neutros (visual de app profissional)
BG = "#0B0B0F"
SIDEBAR = "#0F0F15"
CARD = "#15151D"
CARD_HI = "#1F1F2A"
BORDER = "#272735"
ACCENT = "#8B5CF6"
ACCENT_HI = "#A78BFA"
ACCENT_DK = "#4C1D95"
TEXT = "#EDEBF7"
MUTED = "#8A8799"
SUCCESS = "#22C55E"
WARNING = "#F59E0B"
DANGER = "#EF4444"
DANGER_HI = "#F87171"

HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
POWER_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
GAMEBAR_KEY = r"HKCU\Software\Microsoft\GameBar"
RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"

# Processos que nunca são encerrados pelo app (o Windows pode travar sem eles)
PROTECTED = {
    "system", "system idle process", "registry", "memory compression", "smss.exe",
    "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe",
    "taskhostw.exe", "ctfmon.exe", "searchhost.exe", "startmenuexperiencehost.exe",
}

# Apps da Microsoft que costumam ser inúteis. Não estão aqui: Loja, Calculadora,
# Fotos, Terminal, Bloco de Notas, Edge, Xbox, Game Bar, Câmera e Defender.
BLOAT_APPS = [
    ("Microsoft.BingNews", "Notícias"),
    ("Microsoft.BingWeather", "Clima"),
    ("Microsoft.GetHelp", "Obter Ajuda"),
    ("Microsoft.Getstarted", "Dicas do Windows"),
    ("Microsoft.MicrosoftSolitaireCollection", "Paciência (Solitaire)"),
    ("Microsoft.People", "Pessoas"),
    ("Microsoft.WindowsFeedbackHub", "Central de Comentários"),
    ("Microsoft.YourPhone", "Vincular ao Celular"),
    ("Microsoft.ZuneMusic", "Groove / Música"),
    ("Microsoft.ZuneVideo", "Filmes e TV"),
    ("Microsoft.MicrosoftOfficeHub", "Atalho do Office"),
    ("Microsoft.Todos", "Microsoft To Do"),
    ("Clipchamp.Clipchamp", "Clipchamp"),
    ("MicrosoftTeams", "Teams (pessoal)"),
    ("Microsoft.549981C3F5F10", "Cortana"),
]

NAV = [
    ("painel", "Painel"),
    ("otimizar", "Otimizar jogo"),
    ("processos", "Processos"),
    ("limpeza", "Limpeza"),
    ("debloat", "Debloat"),
    ("sistema", "Sistema"),
    ("registro", "Registro"),
    ("config", "Configurações"),
]


SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "DogOptimizer")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
DEFAULT_SETTINGS = {"animations": True, "intro": True}


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as handle:
            return {**DEFAULT_SETTINGS, **json.load(handle)}
    except (OSError, ValueError):
        return dict(DEFAULT_SETTINGS)


def save_settings(data) -> bool:
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        return True
    except OSError:
        return False


# ============================================================ utilidades

def F(size, weight="normal"):
    return ctk.CTkFont(family="Segoe UI", size=size, weight=weight)


def run(args, timeout=120):
    """Executa um comando e devolve (sucesso, saída). Decodifica como o Windows usa."""
    try:
        result = subprocess.run(args, capture_output=True, creationflags=NO_WINDOW,
                                timeout=timeout)
        raw = result.stdout + result.stderr
        text = raw.decode("cp850" if IS_WINDOWS else "utf-8", errors="replace")
        return result.returncode == 0, text.strip()
    except Exception as exc:
        return False, str(exc)


def ps(script, timeout=180):
    return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-Command", script], timeout)


def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def human_size(num_bytes: float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def find_guid(text: str):
    for token in text.replace("(", " ").replace(")", " ").split():
        if len(token) == 36 and token.count("-") == 4:
            return token
    return None


def folder_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def clean_folder(path: str) -> int:
    """Apaga o conteúdo de uma pasta (a pasta em si fica). Retorna bytes liberados."""
    freed = 0
    for root, _dirs, files in os.walk(path, topdown=False):
        for name in files:
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
                os.remove(full)
                freed += size
            except OSError:
                continue  # arquivo em uso
        if root != path:
            try:
                os.rmdir(root)
            except OSError:
                pass
    return freed


def cleanup_targets():
    local = os.environ.get("LOCALAPPDATA", "")
    appdata = os.environ.get("APPDATA", "")
    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates = [
        ("temp_user", "Temporários do usuário", tempfile.gettempdir()),
        ("temp_win", "Temporários do Windows", os.path.join(windir, "Temp")),
        ("chrome", "Cache do Google Chrome",
         os.path.join(local, r"Google\Chrome\User Data\Default\Cache")),
        ("edge", "Cache do Microsoft Edge",
         os.path.join(local, r"Microsoft\Edge\User Data\Default\Cache")),
        ("discord", "Cache do Discord", os.path.join(appdata, "discord", "Cache")),
        ("wer", "Relatórios de erro do Windows",
         os.path.join(local, r"Microsoft\Windows\WER")),
    ]
    return [(k, n, p) for k, n, p in candidates if p and os.path.isdir(p)]


def flush_dns() -> bool:
    ok, _ = run(["ipconfig", "/flushdns"])
    return ok


def empty_recycle_bin() -> bool:
    ok, _ = ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
    return ok


def set_power_plan(guid: str) -> bool:
    ok, _ = run(["powercfg", "/setactive", guid])
    if not ok and guid == HIGH_PERF:
        # Alguns notebooks escondem o plano Alto desempenho: cria uma cópia
        ok_dup, out = run(["powercfg", "/duplicatescheme", HIGH_PERF])
        new_guid = find_guid(out) if ok_dup else None
        if new_guid:
            ok, _ = run(["powercfg", "/setactive", new_guid])
    return ok


def read_game_mode() -> bool:
    if not IS_WINDOWS:
        return False
    ok, out = run(["reg", "query", GAMEBAR_KEY, "/v", "AutoGameModeEnabled"])
    return ok and "0x1" in out


def set_game_mode(on: bool) -> bool:
    ok, _ = run(["reg", "add", GAMEBAR_KEY, "/v", "AutoGameModeEnabled",
                 "/t", "REG_DWORD", "/d", "1" if on else "0", "/f"])
    return ok


def ping_ms(host: str = "1.1.1.1"):
    ok, out = run(["ping", "-n", "4", host], timeout=30)
    match = re.search(r"(?:Average|M[ée]dia)\s*=\s*(\d+)\s*ms", out, re.IGNORECASE)
    return int(match.group(1)) if match else None


def installed_apps() -> set:
    ok, out = ps("Get-AppxPackage -AllUsers | ForEach-Object { $_.Name }")
    if not ok:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def remove_app(package: str) -> bool:
    script = (
        f"Get-AppxPackage -AllUsers -Name '{package}' | "
        "Remove-AppxPackage -AllUsers -ErrorAction SilentlyContinue; "
        f"Get-AppxProvisionedPackage -Online | Where-Object DisplayName -eq '{package}' | "
        "Remove-AppxProvisionedPackage -Online -ErrorAction SilentlyContinue"
    )
    ok, _ = ps(script)
    return ok


def restore_point() -> bool:
    ok, _ = ps("Checkpoint-Computer -Description 'Dog Optimizer' "
               "-RestorePointType MODIFY_SETTINGS")
    return ok


def list_startup():
    """Lista [(nome, comando)] dos programas que iniciam com o seu usuário."""
    ok, out = run(["reg", "query", RUN_KEY])
    items = []
    if not ok:
        return items
    for line in out.splitlines():
        if "REG_" not in line:
            continue
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) >= 3:
            items.append((parts[0], parts[-1]))
    return items


def remove_startup(name: str) -> bool:
    ok, _ = run(["reg", "delete", RUN_KEY, "/v", name, "/f"])
    return ok


def sample_processes(cache: dict):
    """Lê processos com CPU e memória. Mantém um cache para o cálculo de CPU ser real."""
    if psutil is None:
        return []
    cores = psutil.cpu_count() or 1
    rows = []
    alive = set()
    for proc in psutil.process_iter(["name"]):
        pid = proc.pid
        alive.add(pid)
        handle = cache.get(pid, proc)
        cache[pid] = handle
        try:
            name = handle.info["name"] if handle.info else handle.name()
            cpu = handle.cpu_percent(None) / cores
            mem = handle.memory_info().rss / 1048576
            rows.append({"pid": pid, "name": name or "?", "cpu": cpu, "mem": mem})
        except (psutil.Error, OSError):
            continue
    for pid in list(cache):
        if pid not in alive:
            del cache[pid]
    return rows


def set_priority(pid: int, level: str):
    """level: 'alta', 'acima' ou 'normal'. Retorna (ok, mensagem)."""
    if psutil is None or not IS_WINDOWS:
        return False, "Disponível apenas no Windows com psutil instalado"
    classes = {
        "alta": psutil.HIGH_PRIORITY_CLASS,
        "acima": psutil.ABOVE_NORMAL_PRIORITY_CLASS,
        "normal": psutil.NORMAL_PRIORITY_CLASS,
    }
    try:
        proc = psutil.Process(pid)
        proc.nice(classes[level])
        return True, f"Prioridade '{level}' aplicada em {proc.name()} (PID {pid})"
    except psutil.AccessDenied:
        return False, "Acesso negado: execute o app como administrador"
    except psutil.NoSuchProcess:
        return False, "O processo não está mais aberto"
    except Exception as exc:
        return False, f"Erro ao ajustar prioridade: {exc}"


def is_protected(name: str, pid: int) -> bool:
    return name.lower() in PROTECTED or pid == os.getpid() or pid <= 4


# ============================================================ componentes

def card(parent, **kwargs):
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=16, border_width=1,
                        border_color=BORDER, **kwargs)


def check(parent, text, var):
    return ctk.CTkCheckBox(parent, text=text, variable=var, fg_color=ACCENT,
                           hover_color=ACCENT_HI, border_color=ACCENT_DK,
                           text_color=TEXT, font=F(13), checkmark_color="#FFFFFF")


def label(parent, text, size=13, color=TEXT, weight="normal", **kwargs):
    return ctk.CTkLabel(parent, text=text, font=F(size, weight), text_color=color, **kwargs)


class ProcessTable(ctk.CTkFrame):
    """Tabela de processos com busca, ordenação por memória e seleção por clique."""

    WIDTHS = [0, 70, 70, 96]

    def __init__(self, master, on_select, min_mem=0, **kwargs):
        super().__init__(master, fg_color=CARD, corner_radius=16, border_width=1,
                         border_color=BORDER, **kwargs)
        self.on_select = on_select
        self.min_mem = min_mem
        self.cache = {}
        self.data = []
        self.rows = []
        self.selected_pid = None

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(16, 8))
        self.search = ctk.CTkEntry(top, placeholder_text="Buscar processo", height=36,
                                   corner_radius=10, fg_color=CARD_HI, border_color=BORDER,
                                   text_color=TEXT, placeholder_text_color=MUTED, font=F(13))
        self.search.pack(side="left", fill="x", expand=True)
        self.search.bind("<KeyRelease>", lambda _e: self.render())

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=14)
        self._grid_widths(head)
        for col, title in enumerate(["Processo", "PID", "CPU", "Memória"]):
            label(head, title, 11, MUTED, anchor="w" if col == 0 else "e").grid(
                row=0, column=col, sticky="ew", padx=6, pady=(0, 4))

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=8, pady=(0, 12))

    def _grid_widths(self, frame):
        frame.grid_columnconfigure(0, weight=1)
        for col, width in enumerate(self.WIDTHS[1:], start=1):
            frame.grid_columnconfigure(col, minsize=width)

    def refresh(self):
        self.data = sample_processes(self.cache)
        self.render()

    def render(self):
        for row in self.rows:
            row.destroy()
        self.rows = []
        query = self.search.get().strip().lower()
        ordered = sorted(self.data, key=lambda d: d["mem"], reverse=True)
        for item in ordered:
            if item["mem"] < self.min_mem:
                continue
            if query and query not in item["name"].lower():
                continue
            selected = item["pid"] == self.selected_pid
            row = ctk.CTkFrame(self.body, fg_color=CARD_HI if selected else "transparent",
                               corner_radius=10, height=34)
            row.pack(fill="x", padx=2, pady=1)
            self._grid_widths(row)
            cells = [item["name"], str(item["pid"]), f"{item['cpu']:.1f}%",
                     f"{item['mem']:.0f} MB"]
            for col, text in enumerate(cells):
                cell = label(row, text, 12, TEXT if col == 0 else MUTED,
                             anchor="w" if col == 0 else "e")
                cell.grid(row=0, column=col, sticky="ew", padx=6, pady=6)
                cell.bind("<Button-1>", lambda _e, i=item: self.select(i))
            row.bind("<Button-1>", lambda _e, i=item: self.select(i))
            self.rows.append(row)
            if len(self.rows) >= 200:
                break

    def select(self, item):
        self.selected_pid = item["pid"]
        self.render()
        self.on_select(item)


# ============================================================ aplicativo

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1140x730")
        self.minsize(1020, 680)
        self.configure(fg_color=BG)

        self.events = queue.Queue()
        self.settings = load_settings()
        self.anim_on = bool(self.settings.get("animations", True))
        self.current_page = None
        self.toast_widget = None
        self.smooth = {}
        self.intro = None
        self.intro_active = False
        self._intro_skip = False
        self.indicator_y = 0.0
        self.indicator_target = 0.0
        self.busy = False
        self.action_buttons = []
        self.pages = {}
        self.nav = {}
        self.log_lines = []
        self.freed_total = 0
        self.ram_before = None
        self.anim_value = 0.0
        self.anim_target = 0.0
        self.anim_done = True
        self.selected_game = None
        self.selected_proc = None
        self.cl_items = {}
        self.cl_vars = {}
        self.cl_rows = []
        self.startup_rows = []
        self.deb_status = {}

        self.opt = {
            "restore": tk.BooleanVar(value=False),
            "temp": tk.BooleanVar(value=True),
            "dns": tk.BooleanVar(value=True),
            "power": tk.BooleanVar(value=True),
            "gamemode": tk.BooleanVar(value=True),
            "priority": tk.BooleanVar(value=True),
        }
        self.cl_dns = tk.BooleanVar(value=False)
        self.cl_recycle = tk.BooleanVar(value=False)
        self.gm_var = tk.BooleanVar(value=read_game_mode())
        self.debloat_vars = {pkg: tk.BooleanVar(value=False) for pkg, _ in BLOAT_APPS}
        self.debloat_restore = tk.BooleanVar(value=True)

        self._build_shell()
        self._page_home()
        self._page_optimize()
        self._page_processes()
        self._page_cleanup()
        self._page_debloat()
        self._page_system()
        self._page_log()
        self._page_settings()
        self.show_page("painel")

        self.after(60, self._drain)
        self.after(30, self._animate)
        self.after(1000, self._update_stats)
        self.after(30, self._smooth_tick)
        self._start_intro()

        if IS_WINDOWS and not is_admin():
            self.log("Modo padrão: execute como administrador para liberar encerramento de "
                     "processos, prioridade e debloat.")
        if psutil is None:
            self.log("psutil não instalado. Instale com: python -m pip install psutil")
        self.log(f"{APP_NAME} {VERSION} iniciado")

    # ------------------------------------------------ estrutura
    def _build_shell(self):
        sidebar = ctk.CTkFrame(self, width=226, fg_color=SIDEBAR, corner_radius=0)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=20, pady=(24, 28))
        ctk.CTkLabel(brand, text="D", width=38, height=38, corner_radius=10,
                     fg_color=ACCENT, text_color="#FFFFFF", font=F(18, "bold")).pack(side="left")
        text_box = ctk.CTkFrame(brand, fg_color="transparent")
        text_box.pack(side="left", padx=12)
        label(text_box, APP_NAME, 15, TEXT, "bold").pack(anchor="w")
        label(text_box, f"Versão {VERSION}", 11, MUTED).pack(anchor="w")

        for key, text in NAV:
            btn = ctk.CTkButton(sidebar, text=text, anchor="w", height=40, corner_radius=10,
                                fg_color="transparent", hover_color=CARD_HI, text_color=MUTED,
                                font=F(14), command=lambda k=key: self.show_page(k))
            btn.pack(fill="x", padx=14, pady=2)
            self.nav[key] = btn

        self.indicator = ctk.CTkFrame(sidebar, width=4, height=22, corner_radius=2,
                                      fg_color=ACCENT)
        self.indicator.place(x=6, y=0)

        footer = ctk.CTkFrame(sidebar, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=20, pady=18)
        admin = is_admin()
        dot_color = SUCCESS if admin else WARNING
        status_row = ctk.CTkFrame(footer, fg_color="transparent")
        status_row.pack(anchor="w")
        ctk.CTkLabel(status_row, text="●", text_color=dot_color, font=F(12)).pack(side="left")
        label(status_row, "Administrador" if admin else "Modo padrão", 12, MUTED).pack(
            side="left", padx=6)

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)

        bar = card(main)
        bar.pack(side="bottom", fill="x", padx=28, pady=(0, 22))
        top = ctk.CTkFrame(bar, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(14, 6))
        self.stage_label = label(top, "Pronto", 13, TEXT, "bold")
        self.stage_label.pack(side="left")
        self.pct_label = label(top, "0%", 13, ACCENT_HI, "bold")
        self.pct_label.pack(side="right")
        self.bar = ctk.CTkProgressBar(bar, height=8, corner_radius=4, progress_color=ACCENT,
                                      fg_color=CARD_HI)
        self.bar.pack(fill="x", padx=20, pady=(0, 16))
        self.bar.set(0)

        self.content = ctk.CTkFrame(main, fg_color="transparent")
        self.content.pack(fill="both", expand=True, padx=28, pady=(26, 14))

    def _new_page(self, key, title, subtitle):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        label(frame, title, 24, TEXT, "bold").pack(anchor="w")
        label(frame, subtitle, 13, MUTED).pack(anchor="w", pady=(2, 18))
        self.pages[key] = frame
        return frame

    def _btn(self, parent, text, command, primary=False, danger=False, width=None,
             height=38):
        if danger:
            fg, hover = DANGER, DANGER_HI
        elif primary:
            fg, hover = ACCENT, ACCENT_HI
        else:
            fg, hover = CARD_HI, "#2A2A3B"
        kwargs = {"width": width} if width else {}
        btn = ctk.CTkButton(parent, text=text, command=command, fg_color=fg, hover_color=hover,
                            text_color="#FFFFFF", corner_radius=10, height=height,
                            font=F(13, "bold"), **kwargs)
        self.action_buttons.append(btn)
        return btn

    @staticmethod
    def _ease(t):
        return 1 - (1 - t) ** 3

    def _transition_to(self, key):
        new = self.pages[key]
        old = self.current_page
        if old is new:
            return
        self.current_page = new
        if old is None or not self.anim_on:
            if old is not None:
                old.place_forget()
            new.place(relx=0, rely=0, relwidth=1, relheight=1)
            new.tkraise()
            return
        new.place(relx=0.06, rely=0, relwidth=1, relheight=1)
        new.tkraise()
        self._slide(new, old, 0)

    def _slide(self, new, old, step):
        steps = 9
        if step >= steps:
            new.place(relx=0, rely=0, relwidth=1, relheight=1)
            if old is not new:
                old.place_forget()
            return
        t = (step + 1) / steps
        eased = 1 - (1 - t) ** 3
        new.place(relx=0.06 * (1 - eased), rely=0, relwidth=1, relheight=1)
        self.after(18, lambda: self._slide(new, old, step + 1))

    def _move_indicator(self, key):
        self.update_idletasks()
        btn = self.nav[key]
        self.indicator_target = btn.winfo_y() + (btn.winfo_height() - 22) / 2

    def _target(self, bar, value):
        cur, _old = self.smooth.get(bar, (0.0, 0.0))
        self.smooth[bar] = (cur, value)

    def _smooth_tick(self):
        for bar, (cur, target) in list(self.smooth.items()):
            cur = cur + (target - cur) * 0.12 if self.anim_on else target
            self.smooth[bar] = (cur, target)
            bar.set(cur)
        if self.anim_on:
            self.indicator_y += (self.indicator_target - self.indicator_y) * 0.25
        else:
            self.indicator_y = self.indicator_target
        self.indicator.place(x=6, y=self.indicator_y)
        self.after(30, self._smooth_tick)

    def _fade(self, a0, a1, ms, done=None):
        if not self.anim_on:
            self.attributes("-alpha", a1)
            if done:
                done()
            return
        steps = max(1, ms // 16)

        def step(i):
            self.attributes("-alpha", a0 + (a1 - a0) * (i / steps))
            if i < steps:
                self.after(16, lambda: step(i + 1))
            elif done:
                done()

        step(0)

    def _toast(self, text, color=SUCCESS):
        if self.toast_widget is not None:
            self.toast_widget.destroy()
        box = ctk.CTkFrame(self, fg_color=CARD_HI, corner_radius=12, border_width=1,
                           border_color=color)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(padx=16, pady=12)
        ctk.CTkLabel(row, text="●", text_color=color, font=F(12)).pack(side="left")
        ctk.CTkLabel(row, text=text, text_color=TEXT, font=F(13, "bold")).pack(side="left",
                                                                             padx=10)
        self.toast_widget = box
        self._toast_step(box, 0)

    def _toast_step(self, box, step):
        if box is not self.toast_widget:
            return
        frames_in, hold, frames_out = (12, 140, 12) if self.anim_on else (1, 140, 1)
        if step < frames_in:
            t = (step + 1) / frames_in
            x = 1.06 - 0.32 * (1 - (1 - t) ** 3)
        elif step < frames_in + hold:
            x = 0.74
        elif step < frames_in + hold + frames_out:
            t = (step - frames_in - hold + 1) / frames_out
            x = 0.74 + 0.32 * t * t
        else:
            box.destroy()
            self.toast_widget = None
            return
        box.place(relx=x, rely=0.93, anchor="se")
        self.after(16, lambda: self._toast_step(box, step + 1))

    # ------------------------------------------------ tela de entrada
    def _start_intro(self):
        if not self.settings.get("intro", True):
            self.attributes("-alpha", 1.0)
            return
        self.attributes("-alpha", 0.0)
        self.intro_active = True
        self._intro_skip = False
        self.intro = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.intro.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.intro.tkraise()
        self.intro_canvas = tk.Canvas(self.intro, width=180, height=180, bg=BG,
                                      highlightthickness=0)
        self.intro_canvas.place(relx=0.5, rely=0.38, anchor="center")
        self.intro_title = ctk.CTkLabel(self.intro, text="", font=F(34, "bold"),
                                        text_color=TEXT)
        self.intro_title.place(relx=0.5, rely=0.58, anchor="center")
        sub = label(self.intro, "Manutenção e otimização para Windows", 13, MUTED)
        sub.place(relx=0.5, rely=0.65, anchor="center")
        self.intro_bar = ctk.CTkProgressBar(self.intro, width=360, height=6, corner_radius=3,
                                            progress_color=ACCENT, fg_color=CARD_HI)
        self.intro_bar.place(relx=0.5, rely=0.78, anchor="center")
        self.intro_bar.set(0)
        self.intro_stage = label(self.intro, "", 12, MUTED)
        self.intro_stage.place(relx=0.5, rely=0.84, anchor="center")
        hint = label(self.intro, "Clique ou pressione Enter para pular", 10, BORDER)
        hint.place(relx=0.5, rely=0.95, anchor="center")
        self.bind("<Return>", self._skip_intro)
        self.bind("<Button-1>", self._skip_intro)
        self._intro_t0 = time.perf_counter()
        self._intro_idx = 0
        self._fade(0.0, 1.0, 300)
        self.after(16, self._intro_tick)

    def _skip_intro(self, _event=None):
        if self.intro_active:
            self._intro_skip = True

    def _intro_tick(self):
        if not self.intro_active:
            return
        t = time.perf_counter() - self._intro_t0
        if self._intro_skip:
            t = 99.0
        steps = [
            (0.45, "Verificando permissões", is_admin),
            (1.05, "Carregando monitor do sistema",
             lambda: psutil.cpu_percent(interval=None) if psutil else None),
            (1.65, "Lendo configurações do Windows", read_game_mode),
            (2.25, "Preparando interface", None),
        ]
        while self._intro_idx < len(steps) and t >= steps[self._intro_idx][0]:
            _when, text, check_fn = steps[self._intro_idx]
            if check_fn:
                check_fn()
            self.intro_stage.configure(text=text)
            self._intro_idx += 1

        radius = 58 * self._ease(min(t / 0.6, 1.0))
        c = self.intro_canvas
        c.delete("all")
        if radius > 1:
            ring = radius + 14
            c.create_oval(90 - ring, 90 - ring, 90 + ring, 90 + ring, outline=ACCENT_DK, width=2)
            c.create_oval(90 - radius, 90 - radius, 90 + radius, 90 + radius, fill=ACCENT,
                          outline="")
        if radius > 30:
            c.create_text(90, 90, text="D", fill="#FFFFFF", font=("Segoe UI", 28, "bold"))

        n = int(len(APP_NAME) * min(max((t - 0.5) / 0.9, 0.0), 1.0))
        cursor = "|" if n < len(APP_NAME) else ""
        self.intro_title.configure(text=APP_NAME[:n] + cursor)
        self.intro_bar.set(min(t / 2.6, 1.0))

        if t >= 3.0:
            self._finish_intro()
            return
        self.after(16, self._intro_tick)

    def _finish_intro(self):
        self.intro_active = False
        self.unbind("<Return>")
        self.unbind("<Button-1>")
        self._fade(1.0, 0.0, 180, self._drop_intro)

    def _drop_intro(self):
        if self.intro is not None:
            self.intro.destroy()
            self.intro = None
        self._fade(0.0, 1.0, 260)

    # ------------------------------------------------ configurações
    def _page_settings(self):
        f = self._new_page("config", "Configurações", "Preferências do Dog Optimizer")
        box = card(f)
        box.pack(fill="x")
        rows = [
            ("animations", "Animações", "Transições entre páginas, barras suaves e notificações."),
            ("intro", "Tela de entrada", "Mostra a animação de abertura ao iniciar o app."),
        ]
        for key, title, desc in rows:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=22, pady=18)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left")
            label(info, title, 14, TEXT, "bold").pack(anchor="w")
            label(info, desc, 12, MUTED).pack(anchor="w")
            var = tk.BooleanVar(value=bool(self.settings.get(key, True)))
            ctk.CTkSwitch(row, text="", variable=var, progress_color=ACCENT,
                          command=lambda k=key, v=var: self._set_setting(k, v.get())).pack(
                side="right")

    def _set_setting(self, key, value):
        self.settings[key] = value
        if key == "animations":
            self.anim_on = value
        saved = save_settings(self.settings)
        note = "" if saved else " (não foi possível salvar)"
        self.log(f"Configuração '{key}' definida como {'ativada' if value else 'desativada'}{note}")
        self._toast("Configuração salva")

    def show_page(self, key):
        self._transition_to(key)
        self._move_indicator(key)
        self._show_page_data(key)

    def _show_page_data(self, key):
        for k, btn in self.nav.items():
            if k == key:
                btn.configure(fg_color=CARD_HI, text_color=TEXT)
            else:
                btn.configure(fg_color="transparent", text_color=MUTED)
        if key == "otimizar":
            self.table_game.refresh()
        elif key == "processos":
            self.table_all.refresh()
        elif key == "debloat":
            self._bg(installed_apps, self._apply_installed)
        elif key == "sistema":
            self._load_startup()

    # ------------------------------------------------ painel
    def _page_home(self):
        f = self._new_page("painel", "Painel", "Visão geral do computador em tempo real")

        stats = ctk.CTkFrame(f, fg_color="transparent")
        stats.pack(fill="x")
        self.cpu_val, self.cpu_bar, self.cpu_sub = self._stat(stats, "Processador")
        self.ram_val, self.ram_bar, self.ram_sub = self._stat(stats, "Memória")
        self.disk_val, self.disk_bar, self.disk_sub = self._stat(stats, "Disco do sistema")
        self.proc_val, self.proc_bar, self.proc_sub = self._stat(stats, "Processos")

        middle = ctk.CTkFrame(f, fg_color="transparent")
        middle.pack(fill="both", expand=True, pady=(16, 0))

        info = card(middle)
        info.pack(side="left", fill="both", expand=True, padx=(0, 12))
        label(info, "Sistema", 15, TEXT, "bold").pack(anchor="w", padx=20, pady=(18, 10))
        self.info_rows = {}
        for key, name in [("os", "Sistema operacional"), ("cpu", "Processador"),
                          ("ram", "Memória total"), ("uptime", "Ligado há"),
                          ("admin", "Permissões")]:
            row = ctk.CTkFrame(info, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=4)
            label(row, name, 12, MUTED).pack(side="left")
            self.info_rows[key] = label(row, "--", 12, TEXT)
            self.info_rows[key].pack(side="right")
        self._fill_system_info()

        actions = card(middle, width=320)
        actions.pack(side="right", fill="y")
        actions.pack_propagate(False)
        label(actions, "Ações rápidas", 15, TEXT, "bold").pack(anchor="w", padx=20,
                                                               pady=(18, 4))
        label(actions, "Limpa temporários, DNS e ativa o plano de Alto desempenho.",
              12, MUTED, wraplength=270, justify="left").pack(anchor="w", padx=20)
        self._btn(actions, "Otimização rápida", self.on_quick, primary=True,
                  height=42).pack(fill="x", padx=20, pady=(14, 18))

        label(actions, "Latência de rede", 15, TEXT, "bold").pack(anchor="w", padx=20)
        label(actions, "Média de 4 pings para 1.1.1.1", 12, MUTED).pack(anchor="w", padx=20)
        self.ping_val = label(actions, "--", 26, TEXT, "bold")
        self.ping_val.pack(anchor="w", padx=20, pady=(8, 8))
        self._btn(actions, "Testar agora", self._run_ping, height=38).pack(
            fill="x", padx=20, pady=(0, 18))

    def _stat(self, parent, title):
        c = card(parent)
        c.pack(side="left", fill="x", expand=True, padx=(0, 12))
        label(c, title, 12, MUTED).pack(anchor="w", padx=18, pady=(16, 0))
        val = label(c, "--", 28, TEXT, "bold")
        val.pack(anchor="w", padx=18)
        sub = label(c, "", 11, MUTED)
        sub.pack(anchor="w", padx=18)
        bar = ctk.CTkProgressBar(c, height=6, corner_radius=3, progress_color=ACCENT,
                                 fg_color=CARD_HI)
        bar.pack(fill="x", padx=18, pady=(10, 18))
        bar.set(0)
        return val, bar, sub

    def _fill_system_info(self):
        cpu_name = os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or "--"
        self.info_rows["os"].configure(text=f"{platform.system()} {platform.release()}")
        self.info_rows["cpu"].configure(text=cpu_name[:44])
        if psutil:
            self.info_rows["ram"].configure(
                text=human_size(psutil.virtual_memory().total))
        self.info_rows["admin"].configure(
            text="Administrador" if is_admin() else "Padrão (limitado)")

    def _update_stats(self):
        if psutil is not None:
            cpu = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            disk_path = os.path.expandvars("%SystemDrive%\\") if IS_WINDOWS else "/"
            try:
                disk = psutil.disk_usage(disk_path)
                disk_pct = disk.percent
                disk_text = f"{human_size(disk.free)} livres"
            except OSError:
                disk_pct, disk_text = 0, "--"
            count = len(psutil.pids())
            uptime = int(time.time() - psutil.boot_time())
            hours, rem = divmod(uptime, 3600)

            self.cpu_val.configure(text=f"{cpu:.0f}%")
            self._target(self.cpu_bar, cpu / 100)
            self.cpu_sub.configure(text=f"{psutil.cpu_count()} núcleos")
            self.ram_val.configure(text=f"{mem.percent:.0f}%")
            self._target(self.ram_bar, mem.percent / 100)
            self.ram_sub.configure(text=f"{human_size(mem.used)} em uso")
            self.disk_val.configure(text=f"{disk_pct:.0f}%")
            self._target(self.disk_bar, disk_pct / 100)
            self.disk_sub.configure(text=disk_text)
            self.proc_val.configure(text=str(count))
            self._target(self.proc_bar, min(count / 400, 1.0))
            self.proc_sub.configure(text=f"ligado há {hours}h {rem // 60}min")
        self.after(1000, self._update_stats)

    def _run_ping(self):
        self.ping_val.configure(text="...")
        self._bg(ping_ms, self._apply_ping)

    def _apply_ping(self, value):
        if value is None:
            self.ping_val.configure(text="Sem resposta", text_color=DANGER)
            self.log("Teste de latência falhou (sem resposta)")
            return
        color = SUCCESS if value < 40 else WARNING if value < 100 else DANGER
        self.ping_val.configure(text=f"{value} ms", text_color=color)
        self.log(f"Latência média: {value} ms")

    # ------------------------------------------------ otimizar jogo
    def _page_optimize(self):
        f = self._new_page("otimizar", "Otimizar jogo",
                           "Escolha o processo do jogo e aplique as otimizações")
        body = ctk.CTkFrame(f, fg_color="transparent")
        body.pack(fill="both", expand=True)

        self.table_game = ProcessTable(body, on_select=self._pick_game, min_mem=50)
        self.table_game.pack(side="left", fill="both", expand=True, padx=(0, 14))

        side = card(body, width=330)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        label(side, "Jogo selecionado", 12, MUTED).pack(anchor="w", padx=20, pady=(20, 0))
        self.game_label = label(side, "Nenhum", 17, TEXT, "bold", wraplength=290,
                                justify="left")
        self.game_label.pack(anchor="w", padx=20, pady=(4, 16))

        label(side, "O que aplicar", 12, MUTED).pack(anchor="w", padx=20)
        options = [
            ("Criar ponto de restauração", "restore"),
            ("Limpar temporários", "temp"),
            ("Limpar cache de DNS", "dns"),
            ("Plano Alto desempenho", "power"),
            ("Modo de Jogo do Windows", "gamemode"),
            ("Prioridade alta no processo", "priority"),
        ]
        for text, key in options:
            check(side, text, self.opt[key]).pack(anchor="w", padx=20, pady=5)

        self._btn(side, "Otimizar jogo", self.on_game, primary=True, height=46).pack(
            side="bottom", fill="x", padx=20, pady=20)

    def _pick_game(self, item):
        self.selected_game = item
        self.game_label.configure(text=f"{item['name']}\nPID {item['pid']}")

    # ------------------------------------------------ processos
    def _page_processes(self):
        f = self._new_page("processos", "Processos",
                           "Ajuste prioridade ou encerre processos que você escolher")
        body = ctk.CTkFrame(f, fg_color="transparent")
        body.pack(fill="both", expand=True)

        self.table_all = ProcessTable(body, on_select=self._pick_proc, min_mem=0)
        self.table_all.pack(side="left", fill="both", expand=True, padx=(0, 14))

        side = card(body, width=300)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        label(side, "Processo selecionado", 12, MUTED).pack(anchor="w", padx=20, pady=(20, 0))
        self.proc_label = label(side, "Nenhum", 17, TEXT, "bold", wraplength=260,
                                justify="left")
        self.proc_label.pack(anchor="w", padx=20, pady=(4, 20))

        label(side, "Prioridade", 12, MUTED).pack(anchor="w", padx=20)
        for text, level in [("Alta", "alta"), ("Acima do normal", "acima"),
                            ("Normal", "normal")]:
            self._btn(side, text, lambda lv=level: self._do_priority(lv)).pack(
                fill="x", padx=20, pady=4)

        label(side, "Encerrar", 12, MUTED).pack(anchor="w", padx=20, pady=(18, 0))
        self._btn(side, "Encerrar processo", self._do_end, danger=True).pack(
            fill="x", padx=20, pady=4)
        label(side, "Processos do sistema não podem ser encerrados pelo app.", 11,
              MUTED, wraplength=260, justify="left").pack(anchor="w", padx=20, pady=(6, 0))

    def _pick_proc(self, item):
        self.selected_proc = item
        self.proc_label.configure(text=f"{item['name']}\nPID {item['pid']}")

    def _do_priority(self, level):
        if not self.selected_proc:
            self.log("Escolha um processo na lista")
            return
        item = self.selected_proc
        if is_protected(item["name"], item["pid"]):
            self.log(f"{item['name']} é protegido e não pode ser alterado")
            return
        _ok, msg = set_priority(item["pid"], level)
        self.log(msg)

    def _do_end(self):
        if not self.selected_proc:
            self.log("Escolha um processo na lista")
            return
        item = self.selected_proc
        if is_protected(item["name"], item["pid"]):
            self.log(f"{item['name']} é protegido do sistema e não pode ser encerrado")
            return
        if not messagebox.askyesno(
                "Encerrar processo",
                f"Encerrar {item['name']} (PID {item['pid']})?\n\n"
                "Dados não salvos nesse programa podem ser perdidos.", parent=self):
            return
        try:
            proc = psutil.Process(item["pid"])
            proc.terminate()
            proc.wait(timeout=3)
            self.log(f"{item['name']} encerrado")
        except psutil.TimeoutExpired:
            self.log(f"{item['name']} ainda está aberto. Ele pode estar pedindo confirmação.")
        except psutil.AccessDenied:
            self.log("Acesso negado: execute o app como administrador")
        except psutil.NoSuchProcess:
            self.log("O processo já foi encerrado")
        except Exception as exc:
            self.log(f"Erro ao encerrar: {exc}")
        self.table_all.refresh()

    # ------------------------------------------------ limpeza
    def _page_cleanup(self):
        f = self._new_page("limpeza", "Limpeza",
                           "Veja quanto cada cache ocupa antes de decidir o que apagar")
        top = ctk.CTkFrame(f, fg_color="transparent")
        top.pack(fill="x")
        self._btn(top, "Analisar", self._scan_cleanup, width=140).pack(side="left")
        self._btn(top, "Limpar selecionados", self._clean_selected, primary=True,
                  width=190).pack(side="left", padx=10)
        self.cl_total_label = label(top, "", 12, MUTED)
        self.cl_total_label.pack(side="right")

        self.cl_list = card(f)
        self.cl_list.pack(fill="both", expand=True, pady=(16, 12))
        self.cl_frame = ctk.CTkScrollableFrame(self.cl_list, fg_color="transparent")
        self.cl_frame.pack(fill="both", expand=True, padx=8, pady=8)

        extras = card(f)
        extras.pack(fill="x")
        row = ctk.CTkFrame(extras, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=14)
        check(row, "Limpar cache de DNS", self.cl_dns).pack(side="left", padx=(0, 24))
        check(row, "Esvaziar lixeira", self.cl_recycle).pack(side="left")
        self.freed_label = label(row, "Liberado nesta sessão: 0 B", 12, MUTED)
        self.freed_label.pack(side="right")

    def _scan_cleanup(self):
        self.stage_label.configure(text="Analisando pastas")
        self._bg(self._scan_work, self._apply_scan)

    def _scan_work(self):
        result = []
        for key, name, path in cleanup_targets():
            result.append((key, name, path, folder_size(path)))
        return result

    def _apply_scan(self, result):
        for row in self.cl_rows:
            row.destroy()
        self.cl_rows = []
        self.cl_items = {}
        total = 0
        for key, name, path, size in result:
            total += size
            self.cl_items[key] = (name, path)
            var = self.cl_vars.setdefault(key, tk.BooleanVar(value=size > 0))
            row = ctk.CTkFrame(self.cl_frame, fg_color="transparent")
            row.pack(fill="x", padx=6, pady=3)
            check(row, name, var).pack(side="left", padx=10, pady=8)
            label(row, path, 10, MUTED).pack(side="left", padx=12)
            label(row, human_size(size), 13, TEXT, "bold").pack(side="right", padx=14)
            self.cl_rows.append(row)
        self.cl_total_label.configure(text=f"Total analisado: {human_size(total)}")
        self.stage_label.configure(text="Análise concluída")
        self.log(f"Análise de limpeza: {human_size(total)} em caches")

    def _clean_selected(self):
        steps = []
        for key, (name, path) in self.cl_items.items():
            if self.cl_vars.get(key) and self.cl_vars[key].get():
                steps.append((f"Limpando {name}", lambda p=path: self._s_clean(p)))
        if self.cl_dns.get():
            steps.append(("Limpando DNS", self._s_dns))
        if self.cl_recycle.get():
            steps.append(("Esvaziando lixeira", self._s_recycle))
        if not steps:
            self.log("Nada selecionado para limpar. Clique em Analisar primeiro.")
            return
        self._start_job("Limpeza", steps, "Limpeza concluída")

    # ------------------------------------------------ debloat
    def _page_debloat(self):
        f = self._new_page("debloat", "Debloat",
                           "Remova apps da Microsoft que você não usa")
        notice = card(f)
        notice.pack(fill="x")
        label(notice, "Marque apenas o que não usa. Os apps podem ser reinstalados pela "
                      "Microsoft Store. Cada item mostra se está instalado no seu PC.",
              12, MUTED, wraplength=900, justify="left").pack(anchor="w", padx=20, pady=14)

        tools = ctk.CTkFrame(f, fg_color="transparent")
        tools.pack(fill="x", pady=12)
        self._btn(tools, "Marcar todos", lambda: self._set_all_debloat(True),
                  width=140).pack(side="left", padx=(0, 8))
        self._btn(tools, "Desmarcar todos", lambda: self._set_all_debloat(False),
                  width=140).pack(side="left", padx=(0, 8))
        check(tools, "Criar ponto de restauração antes", self.debloat_restore).pack(
            side="left", padx=16)

        box = card(f)
        box.pack(fill="both", expand=True)
        scroll = ctk.CTkScrollableFrame(box, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=8, pady=8)
        for pkg, name in BLOAT_APPS:
            row = ctk.CTkFrame(scroll, fg_color="transparent")
            row.pack(fill="x", padx=6, pady=2)
            check(row, name, self.debloat_vars[pkg]).pack(side="left", padx=10, pady=7)
            status = label(row, "verificando...", 11, MUTED)
            status.pack(side="right", padx=14)
            self.deb_status[pkg] = status

        self._btn(f, "Remover selecionados", self.on_debloat, danger=True, height=44).pack(
            anchor="w", pady=(14, 0))

    def _set_all_debloat(self, value):
        for var in self.debloat_vars.values():
            var.set(value)

    def _apply_installed(self, installed):
        for pkg, lbl in self.deb_status.items():
            if pkg in installed:
                lbl.configure(text="Instalado", text_color=WARNING)
            else:
                lbl.configure(text="Não encontrado", text_color=MUTED)

    def on_debloat(self):
        selected = [(p, n) for p, n in BLOAT_APPS if self.debloat_vars[p].get()]
        if not selected:
            self.log("Nenhum app marcado")
            return
        if not messagebox.askyesno(
                "Confirmar remoção",
                f"Remover {len(selected)} apps da Microsoft para todos os usuários?\n\n"
                "Eles podem ser reinstalados pela Microsoft Store.", parent=self):
            return
        steps = []
        if self.debloat_restore.get():
            steps.append(("Criando ponto de restauração", self._s_restore))
        for pkg, name in selected:
            steps.append((f"Removendo {name}", lambda p=pkg, n=name: self._s_remove_app(p, n)))
        self.log(f"Iniciando remoção de {len(selected)} apps")
        self._start_job("Removendo apps", steps, f"{len(selected)} apps processados")

    # ------------------------------------------------ sistema
    def _page_system(self):
        f = self._new_page("sistema", "Sistema", "Energia, desempenho e inicialização")

        top = ctk.CTkFrame(f, fg_color="transparent")
        top.pack(fill="x")

        power = card(top)
        power.pack(side="left", fill="both", expand=True, padx=(0, 12))
        label(power, "Plano de energia", 15, TEXT, "bold").pack(anchor="w", padx=20,
                                                                pady=(18, 6))
        label(power, "Alto desempenho mantém a CPU com mais energia disponível.", 12, MUTED,
              wraplength=380, justify="left").pack(anchor="w", padx=20)
        row = ctk.CTkFrame(power, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=16)
        for text, guid, name in [("Alto desempenho", HIGH_PERF, "Alto desempenho"),
                                 ("Equilibrado", BALANCED, "Equilibrado"),
                                 ("Economia", POWER_SAVER, "Economia de energia")]:
            self._btn(row, text, lambda g=guid, n=name: self._job_power(g, n),
                      primary=(guid == HIGH_PERF), width=140).pack(side="left", padx=(4, 8))

        game = card(top, width=320)
        game.pack(side="right", fill="y")
        game.pack_propagate(False)
        label(game, "Modo de Jogo do Windows", 15, TEXT, "bold").pack(anchor="w", padx=20,
                                                                      pady=(18, 6))
        label(game, "Prioriza recursos para o jogo em primeiro plano.", 12, MUTED,
              wraplength=270, justify="left").pack(anchor="w", padx=20)
        ctk.CTkSwitch(game, text="Ativado", variable=self.gm_var, progress_color=ACCENT,
                      font=F(13), command=self._toggle_game_mode).pack(anchor="w", padx=20,
                                                                       pady=20)
        self._btn(game, "Restaurar padrão do Windows", self._job_restore_defaults,
                  height=38).pack(side="bottom", fill="x", padx=20, pady=20)

        mid = ctk.CTkFrame(f, fg_color="transparent")
        mid.pack(fill="both", expand=True, pady=(14, 0))

        net = card(mid, width=320)
        net.pack(side="left", fill="y", padx=(0, 12))
        net.pack_propagate(False)
        label(net, "Rede", 15, TEXT, "bold").pack(anchor="w", padx=20, pady=(18, 6))
        label(net, "Limpar o cache de DNS pode resolver sites que não abrem.", 12, MUTED,
              wraplength=270, justify="left").pack(anchor="w", padx=20)
        self._btn(net, "Limpar cache de DNS", self._job_dns, height=40).pack(
            fill="x", padx=20, pady=(16, 8))
        self._btn(net, "Testar latência", self._run_ping, height=40).pack(
            fill="x", padx=20)

        startup = card(mid)
        startup.pack(side="right", fill="both", expand=True)
        head = ctk.CTkFrame(startup, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(18, 6))
        label(head, "Inicialização com o Windows", 15, TEXT, "bold").pack(side="left")
        self._btn(head, "Atualizar", self._load_startup, width=110, height=32).pack(side="right")
        label(startup, "Programas que abrem sozinhos ao entrar na sua conta.", 12, MUTED).pack(
            anchor="w", padx=20)
        self.startup_box = ctk.CTkScrollableFrame(startup, fg_color="transparent")
        self.startup_box.pack(fill="both", expand=True, padx=8, pady=12)

    def _toggle_game_mode(self):
        on = self.gm_var.get()
        self._start_job("Modo de Jogo", [("Modo de Jogo", lambda: self._s_gamemode(on))],
                        "Modo de Jogo atualizado")

    def _job_power(self, guid, name):
        self._start_job(f"Ativando {name}", [(name, lambda: self._s_power(guid, name))],
                        f"Plano {name} ativo")

    def _job_dns(self):
        self._start_job("Limpando DNS", [("DNS", self._s_dns)], "DNS limpo")

    def _job_restore_defaults(self):
        self.gm_var.set(True)
        steps = [
            ("Plano Equilibrado", lambda: self._s_power(BALANCED, "Equilibrado")),
            ("Modo de Jogo", lambda: self._s_gamemode(True)),
        ]
        self._start_job("Restaurando padrão", steps, "Configurações padrão restauradas")

    def _load_startup(self):
        self._bg(list_startup, self._apply_startup)

    def _apply_startup(self, items):
        for row in self.startup_rows:
            row.destroy()
        self.startup_rows = []
        if not items:
            lbl = label(self.startup_box, "Nenhum programa na inicialização.", 12, MUTED)
            lbl.pack(anchor="w", padx=10, pady=10)
            self.startup_rows.append(lbl)
            return
        for name, command in items:
            row = ctk.CTkFrame(self.startup_box, fg_color="transparent")
            row.pack(fill="x", padx=4, pady=3)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=6)
            label(info, name, 13, TEXT, "bold").pack(anchor="w")
            short = command if len(command) <= 60 else command[:57] + "..."
            label(info, short, 10, MUTED).pack(anchor="w")
            self._btn(row, "Remover", lambda n=name: self._remove_startup(n), danger=False,
                      width=100, height=32).pack(side="right", padx=6)
            self.startup_rows.append(row)

    def _remove_startup(self, name):
        if not messagebox.askyesno(
                "Remover da inicialização",
                f"Impedir que '{name}' abra com o Windows?\n\n"
                "O programa continua instalado; só deixa de iniciar sozinho.", parent=self):
            return
        self._bg(lambda: remove_startup(name),
                 lambda ok: (self.log(f"Inicialização removida: {name}" if ok
                                      else f"Não foi possível remover {name}"),
                             self._load_startup()))

    # ------------------------------------------------ registro
    def _page_log(self):
        f = self._new_page("registro", "Registro", "Tudo que o app fez nesta sessão")
        self.log_box = ctk.CTkTextbox(f, fg_color=CARD, text_color=TEXT, corner_radius=16,
                                      border_width=1, border_color=BORDER,
                                      font=ctk.CTkFont(family="Consolas", size=12), wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(state="disabled")
        bottom = ctk.CTkFrame(f, fg_color="transparent")
        bottom.pack(fill="x", pady=(12, 0))
        self._btn(bottom, "Exportar para a Área de Trabalho", self._export_log,
                  width=260).pack(side="left")
        self._btn(bottom, "Limpar", self._clear_log, width=100).pack(side="right")

    def _export_log(self):
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desktop):
            desktop = os.path.expanduser("~")
        path = os.path.join(desktop, "dog-optimizer-registro.txt")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(self.log_lines))
            self.log(f"Registro exportado para {path}")
        except OSError as exc:
            self.log(f"Não foi possível exportar: {exc}")

    def _clear_log(self):
        self.log_lines = []
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _append_log(self, message):
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}]  {message}"
        self.log_lines.append(line)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------ eventos e tarefas
    def log(self, message: str):
        self.events.put(("log", message))

    def ui(self, fn):
        """Agenda uma função para rodar na thread da interface."""
        self.events.put(("ui", fn))

    def _bg(self, work, done):
        def target():
            try:
                result = work()
            except Exception as exc:
                self.log(f"Erro: {exc}")
                return
            self.ui(lambda: done(result))
        threading.Thread(target=target, daemon=True).start()

    def _drain(self):
        try:
            while True:
                kind, *data = self.events.get_nowait()
                if kind == "log":
                    self._append_log(data[0])
                elif kind == "ui":
                    data[0]()
                elif kind == "stage":
                    pct, text = data
                    self.anim_target = max(self.anim_target, pct)
                    self.stage_label.configure(text=text)
                elif kind == "freed":
                    self.freed_total += data[0]
                    self.freed_label.configure(
                        text=f"Liberado nesta sessão: {human_size(self.freed_total)}")
                elif kind == "done":
                    self.anim_done = True
                    self.anim_target = 100.0
                    self.busy = False
                    for btn in self.action_buttons:
                        btn.configure(state="normal")
                    self.stage_label.configure(text=data[0])
                    self._toast(data[0])
        except queue.Empty:
            pass
        self.after(60, self._drain)

    def _animate(self):
        if not self.anim_done:
            goal = min(self.anim_target + 10.0, 95.0)
        else:
            goal = 100.0
        if self.anim_value < goal:
            self.anim_value = min(goal, self.anim_value + 0.9)
        self.bar.set(self.anim_value / 100)
        self.pct_label.configure(text=f"{int(self.anim_value)}%")
        self.after(30, self._animate)

    def _start_job(self, label_text, steps, finish_text):
        if self.busy:
            self.log("Aguarde a tarefa atual terminar")
            return
        self.busy = True
        for btn in self.action_buttons:
            btn.configure(state="disabled")
        self.anim_value = 0.0
        self.anim_target = 0.0
        self.anim_done = False
        self.stage_label.configure(text=label_text)
        threading.Thread(target=self._run_steps, args=(steps, finish_text),
                         daemon=True).start()

    def _run_steps(self, steps, finish_text):
        total = max(len(steps), 1)
        for i, (text, fn) in enumerate(steps):
            self.events.put(("stage", int(i * 95 / total), text))
            try:
                freed = fn()
                if freed:
                    self.events.put(("freed", freed))
            except Exception as exc:
                self.log(f"Erro em '{text}': {exc}")
        self.events.put(("stage", 97, "Finalizando"))
        self.events.put(("done", finish_text))

    # passos reutilizáveis: cada um devolve bytes liberados (ou 0)
    def _s_clean(self, path):
        freed = clean_folder(path)
        self.log(f"{os.path.basename(path) or path}: {human_size(freed)} liberados")
        return freed

    def _s_dns(self):
        self.log("Cache de DNS limpo" if flush_dns() else "Não foi possível limpar o DNS")
        return 0

    def _s_recycle(self):
        self.log("Lixeira esvaziada" if empty_recycle_bin()
                 else "Não foi possível esvaziar a lixeira")
        return 0

    def _s_power(self, guid, name):
        ok = set_power_plan(guid)
        self.log(f"Plano de energia: {name}" if ok else f"Não foi possível ativar {name}")
        return 0

    def _s_gamemode(self, on):
        ok = set_game_mode(on)
        state = "ativado" if on else "desativado"
        self.log(f"Modo de Jogo {state}" if ok else "Não foi possível alterar o Modo de Jogo")
        return 0

    def _s_restore(self):
        ok = restore_point()
        self.log("Ponto de restauração criado" if ok
                 else "Ponto de restauração não criado (talvez já exista um recente)")
        return 0

    def _s_remove_app(self, pkg, name):
        remove_app(pkg)
        self.log(f"{name}: processado")
        return 0

    def _s_ram_before(self):
        if psutil is not None:
            self.ram_before = psutil.virtual_memory().available
        return 0

    def _s_ram_after(self):
        if psutil is not None and self.ram_before is not None:
            after = psutil.virtual_memory().available
            delta = after - self.ram_before
            sign = "+" if delta >= 0 else "-"
            self.log(f"Memória disponível: {human_size(self.ram_before)} → "
                     f"{human_size(after)} ({sign}{human_size(abs(delta))})")
            self.ram_before = None
        return 0

    def _s_priority(self, pid, name):
        def run_it():
            if is_protected(name, pid):
                self.log(f"{name} é protegido e não foi alterado")
                return 0
            _ok, msg = set_priority(pid, "alta")
            self.log(msg)
            return 0
        return run_it

    # ------------------------------------------------ otimizações
    def on_quick(self):
        steps = [
            ("Medindo memória", self._s_ram_before),
            ("Limpando temporários", lambda: self._s_clean(tempfile.gettempdir())),
            ("Limpando DNS", self._s_dns),
            ("Ativando Alto desempenho", lambda: self._s_power(HIGH_PERF, "Alto desempenho")),
            ("Verificando memória", self._s_ram_after),
        ]
        self._start_job("Otimização rápida", steps, "PC otimizado")

    def on_game(self):
        game = self.selected_game
        if not game:
            self.log("Escolha um jogo na lista primeiro")
            self.stage_label.configure(text="Escolha um jogo na lista")
            return
        name, pid = game["name"], game["pid"]
        steps = [("Medindo memória", self._s_ram_before)]
        if self.opt["restore"].get():
            steps.append(("Criando ponto de restauração", self._s_restore))
        if self.opt["temp"].get():
            steps.append(("Limpando temporários", lambda: self._s_clean(tempfile.gettempdir())))
        if self.opt["dns"].get():
            steps.append(("Limpando DNS", self._s_dns))
        if self.opt["power"].get():
            steps.append(("Ativando Alto desempenho",
                          lambda: self._s_power(HIGH_PERF, "Alto desempenho")))
        if self.opt["gamemode"].get():
            steps.append(("Ativando Modo de Jogo", lambda: self._s_gamemode(True)))
        if self.opt["priority"].get():
            steps.append((f"Prioridade alta em {name}", self._s_priority(pid, name)))
        steps.append(("Verificando memória", self._s_ram_after))
        self.log(f"Otimizando para {name}")
        self._start_job(f"Otimizando {name}", steps, f"{name} otimizado")


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
