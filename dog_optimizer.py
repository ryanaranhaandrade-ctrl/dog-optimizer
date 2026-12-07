"""
Dog Optimizer 2.0 - otimizador para Windows.

Funções (todas reversíveis ou opcionais):
  * Painel com uso de CPU e memória em tempo real
  * Otimização de jogo com animação de progresso até 100%
  * Limpeza: temporários, cache de DNS e lixeira
  * Debloat: remove apps da Microsoft que você escolher (com ponto de restauração)
  * Sistema: planos de energia e Modo de Jogo do Windows
  * Registro de tudo que foi feito

Não encerra processos sozinho, não desativa antivírus nem o Windows Defender.

Dependências: customtkinter, psutil
"""

import ctypes
import os
import queue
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
except ImportError:  # o app abre mesmo sem psutil, só não mostra CPU/RAM/processos
    psutil = None


APP_NAME = "Dog Optimizer"
VERSION = "2.0.0"

IS_WINDOWS = sys.platform.startswith("win")
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

# Paleta preto + roxo
BG = "#0A0A0F"
SIDEBAR = "#101018"
CARD = "#16161F"
CARD_HI = "#20202E"
PURPLE = "#A855F7"
PURPLE_HI = "#C084FC"
PURPLE_DK = "#6B21A8"
TEXT = "#F5F3FF"
MUTED = "#8E88A3"
DANGER = "#DC2626"
DANGER_HI = "#EF4444"

HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
POWER_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
GAMEBAR_KEY = r"HKCU\Software\Microsoft\GameBar"

# Apps da Microsoft que costumam ser inúteis para a maioria das pessoas.
# Apps essenciais (Loja, Calculadora, Fotos, Terminal, Bloco de Notas, Edge,
# Xbox, Game Bar, Câmera, Defender) NÃO estão nesta lista.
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
    ("jogos", "Jogos"),
    ("limpeza", "Limpeza"),
    ("debloat", "Debloat"),
    ("sistema", "Sistema"),
    ("registro", "Registro"),
]


# ---------------------------------------------------------------- utilidades

def run(args, timeout=120):
    try:
        result = subprocess.run(args, capture_output=True, text=True,
                                creationflags=NO_WINDOW, timeout=timeout)
        return result.returncode == 0, (result.stdout + result.stderr).strip()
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


# ---------------------------------------------------------------- ações reais

def temp_dirs():
    dirs = {tempfile.gettempdir()}
    for var in ("TEMP", "TMP"):
        value = os.environ.get(var)
        if value:
            dirs.add(value)
    if IS_WINDOWS:
        dirs.add(os.path.expandvars(r"%WINDIR%\Temp"))
    return [d for d in dirs if d and os.path.isdir(d)]


def clean_temp_files() -> int:
    """Apaga arquivos temporários que não estão em uso. Retorna bytes liberados."""
    freed = 0
    for folder in temp_dirs():
        for root, _dirs, files in os.walk(folder, topdown=False):
            for name in files:
                path = os.path.join(root, name)
                try:
                    size = os.path.getsize(path)
                    os.remove(path)
                    freed += size
                except OSError:
                    continue  # arquivo em uso, ignora
    return freed


def flush_dns() -> bool:
    ok, _ = run(["ipconfig", "/flushdns"])
    return ok


def empty_recycle_bin() -> bool:
    ok, _ = ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
    return ok


def set_power_plan(guid: str) -> bool:
    ok, _ = run(["powercfg", "/setactive", guid])
    if not ok and guid == HIGH_PERF:
        # Em alguns notebooks o plano Alto desempenho fica oculto: cria uma cópia
        ok_dup, out = run(["powercfg", "/duplicatescheme", HIGH_PERF])
        new_guid = find_guid(out) if ok_dup else None
        if new_guid:
            ok, _ = run(["powercfg", "/setactive", new_guid])
    return ok


def read_game_mode() -> bool:
    ok, out = run(["reg", "query", GAMEBAR_KEY, "/v", "AutoGameModeEnabled"])
    return ok and "0x1" in out


def set_game_mode(on: bool) -> bool:
    ok, _ = run(["reg", "add", GAMEBAR_KEY, "/v", "AutoGameModeEnabled",
                 "/t", "REG_DWORD", "/d", "1" if on else "0", "/f"])
    return ok


def set_process_priority(pid: int):
    """Retorna (ok, mensagem)."""
    if psutil is None:
        return False, "psutil não instalado"
    try:
        proc = psutil.Process(pid)
        proc.nice(psutil.HIGH_PRIORITY_CLASS if IS_WINDOWS else -10)
        return True, f"Prioridade alta aplicada em {proc.name()} (PID {pid})"
    except psutil.AccessDenied:
        return False, "Acesso negado: execute como administrador"
    except psutil.NoSuchProcess:
        return False, "O processo não está mais aberto"
    except Exception as exc:
        return False, f"Erro ao ajustar prioridade: {exc}"


def list_processes() -> dict:
    """Retorna {nome: (pid, memória_MB)} ordenado pelo maior uso de memória."""
    if psutil is None:
        return {}
    found = {}
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            name = proc.info["name"] or ""
            mem_info = proc.info["memory_info"]
            mem_mb = mem_info.rss / 1048576 if mem_info else 0
            lowered = name.lower()
            if not name or lowered.startswith(("system", "registry", "memory compression")):
                continue
            if name not in found or mem_mb > found[name][1]:
                found[name] = (proc.info["pid"], mem_mb)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    ordered = sorted(found.items(), key=lambda kv: kv[1][1], reverse=True)
    return dict(ordered[:150])


def restore_point() -> bool:
    ok, _ = ps("Checkpoint-Computer -Description 'Dog Optimizer' "
               "-RestorePointType MODIFY_SETTINGS")
    return ok


def remove_app(package: str) -> bool:
    script = (
        f"Get-AppxPackage -AllUsers -Name '{package}' | "
        "Remove-AppxPackage -AllUsers -ErrorAction SilentlyContinue; "
        f"Get-AppxProvisionedPackage -Online | Where-Object DisplayName -eq '{package}' | "
        "Remove-AppxProvisionedPackage -Online -ErrorAction SilentlyContinue"
    )
    ok, _ = ps(script)
    return ok


# ---------------------------------------------------------------- componentes visuais

def card(parent, **kwargs):
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=18, **kwargs)


def check(parent, text, var):
    return ctk.CTkCheckBox(parent, text=text, variable=var, fg_color=PURPLE,
                           hover_color=PURPLE_HI, border_color=PURPLE_DK,
                           text_color=TEXT, font=ctk.CTkFont(size=13))


# ---------------------------------------------------------------- aplicativo

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1060x690")
        self.minsize(940, 620)
        self.configure(fg_color=BG)

        self.events = queue.Queue()
        self.busy = False
        self.action_buttons = []
        self.process_map = {}
        self.proc_buttons = []
        self.selected = None  # (nome, pid)
        self.freed_total = 0

        # animação da barra inferior
        self.anim_value = 0.0
        self.anim_target = 0.0
        self.anim_done = True

        # opções
        self.opt_restore = tk.BooleanVar(value=False)
        self.opt_temp = tk.BooleanVar(value=True)
        self.opt_dns = tk.BooleanVar(value=True)
        self.opt_power = tk.BooleanVar(value=True)
        self.opt_gamemode = tk.BooleanVar(value=True)
        self.opt_priority = tk.BooleanVar(value=True)
        self.gm_var = tk.BooleanVar(value=read_game_mode() if IS_WINDOWS else False)
        self.debloat_vars = {pkg: tk.BooleanVar(value=True) for pkg, _ in BLOAT_APPS}
        self.debloat_restore = tk.BooleanVar(value=True)

        self._build_shell()
        self._page_home()
        self._page_games()
        self._page_cleanup()
        self._page_debloat()
        self._page_system()
        self._page_log()
        self.show_page("painel")

        self._refresh_processes()
        self._update_stats()
        self.after(60, self._drain)
        self.after(30, self._animate)

        if IS_WINDOWS and not is_admin():
            self.log("Dica: execute como administrador para liberar todas as funções.")
        if psutil is None:
            self.log("Aviso: psutil não instalado. Rode: python -m pip install psutil")

    # ----- estrutura -----
    def _build_shell(self):
        sidebar = ctk.CTkFrame(self, width=210, fg_color=SIDEBAR, corner_radius=0)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        logo = ctk.CTkFrame(sidebar, fg_color="transparent")
        logo.pack(pady=(26, 26), padx=18, fill="x")
        ctk.CTkLabel(logo, text="D", width=44, height=44, corner_radius=22,
                     fg_color=PURPLE, text_color="#FFFFFF",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")
        ctk.CTkLabel(logo, text="Dog\nOptimizer", justify="left", text_color=TEXT,
                     font=ctk.CTkFont(size=15, weight="bold")).pack(side="left", padx=12)

        self.nav_buttons = {}
        for key, label in NAV:
            btn = ctk.CTkButton(sidebar, text=label, anchor="w", height=42, corner_radius=12,
                                fg_color="transparent", hover_color=CARD_HI,
                                text_color=MUTED, font=ctk.CTkFont(size=14),
                                command=lambda k=key: self.show_page(k))
            btn.pack(fill="x", padx=14, pady=3)
            self.nav_buttons[key] = btn

        ctk.CTkLabel(sidebar, text=f"v{VERSION}", text_color=MUTED).pack(side="bottom", pady=16)

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)

        bar = card(main)
        bar.pack(side="bottom", fill="x", padx=28, pady=(0, 20))
        top = ctk.CTkFrame(bar, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(12, 4))
        self.stage_label = ctk.CTkLabel(top, text="Pronto", text_color=TEXT,
                                        font=ctk.CTkFont(size=13, weight="bold"))
        self.stage_label.pack(side="left")
        self.pct_label = ctk.CTkLabel(top, text="0%", text_color=PURPLE_HI,
                                      font=ctk.CTkFont(size=13, weight="bold"))
        self.pct_label.pack(side="right")
        self.bar = ctk.CTkProgressBar(bar, height=12, progress_color=PURPLE, fg_color=CARD_HI)
        self.bar.pack(fill="x", padx=18, pady=(0, 14))
        self.bar.set(0)

        self.content = ctk.CTkFrame(main, fg_color="transparent")
        self.content.pack(fill="both", expand=True, padx=28, pady=(24, 10))
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

    def _new_page(self, key):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="nsew")
        self.pages = getattr(self, "pages", {})
        self.pages[key] = frame
        return frame

    def _title(self, parent, title, subtitle):
        ctk.CTkLabel(parent, text=title, text_color=TEXT,
                     font=ctk.CTkFont(size=26, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(parent, text=subtitle, text_color=MUTED,
                     font=ctk.CTkFont(size=13)).pack(anchor="w")

    def _btn(self, parent, text, command, primary=False, danger=False,
             width=None, height=40):
        if danger:
            fg, hover = DANGER, DANGER_HI
        elif primary:
            fg, hover = PURPLE, PURPLE_HI
        else:
            fg, hover = CARD_HI, "#2A2A3C"
        kwargs = {"width": width} if width else {}
        btn = ctk.CTkButton(parent, text=text, command=command, fg_color=fg,
                            hover_color=hover, text_color="#FFFFFF", corner_radius=12,
                            height=height, font=ctk.CTkFont(size=13, weight="bold"),
                            **kwargs)
        self.action_buttons.append(btn)
        return btn

    def show_page(self, key):
        self.pages[key].tkraise()
        for k, btn in self.nav_buttons.items():
            if k == key:
                btn.configure(fg_color=CARD_HI, text_color=TEXT)
            else:
                btn.configure(fg_color="transparent", text_color=MUTED)

    # ----- páginas -----
    def _page_home(self):
        f = self._new_page("painel")
        self._title(f, "Painel", "Visão geral do seu computador")

        stats = ctk.CTkFrame(f, fg_color="transparent")
        stats.pack(fill="x", pady=(18, 14))
        self.cpu_val, self.cpu_bar = self._stat_card(stats, "Processador (CPU)")
        self.ram_val, self.ram_bar = self._stat_card(stats, "Memória (RAM)")
        self.proc_count_val, self.proc_count_bar = self._stat_card(stats, "Processos abertos")
        self.proc_count_bar.set(0)

        hero = card(f)
        hero.pack(fill="x", pady=8)
        ctk.CTkLabel(hero, text="Preparar o PC para jogar",
                     font=ctk.CTkFont(size=18, weight="bold"), text_color=TEXT).pack(
            anchor="w", padx=22, pady=(20, 4))
        ctk.CTkLabel(hero, text="Limpa arquivos temporários, limpa o DNS e ativa o plano "
                                "de Alto desempenho em um clique.",
                     text_color=MUTED, wraplength=680, justify="left").pack(anchor="w", padx=22)
        self._btn(hero, "OTIMIZAR AGORA", self.on_quick, primary=True, width=280,
                  height=52).pack(anchor="w", padx=22, pady=20)

    def _stat_card(self, parent, title):
        c = card(parent)
        c.pack(side="left", fill="x", expand=True, padx=(0, 12))
        ctk.CTkLabel(c, text=title, text_color=MUTED).pack(anchor="w", padx=18, pady=(16, 0))
        val = ctk.CTkLabel(c, text="--", font=ctk.CTkFont(size=30, weight="bold"),
                           text_color=TEXT)
        val.pack(anchor="w", padx=18)
        bar = ctk.CTkProgressBar(c, height=8, progress_color=PURPLE, fg_color=CARD_HI)
        bar.pack(fill="x", padx=18, pady=(8, 18))
        bar.set(0)
        return val, bar

    def _page_games(self):
        f = self._new_page("jogos")
        self._title(f, "Jogos", "Escolha um processo em execução e otimize para ele")

        body = ctk.CTkFrame(f, fg_color="transparent")
        body.pack(fill="both", expand=True, pady=(16, 0))

        left = card(body)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(14, 6))
        self.search_entry = ctk.CTkEntry(top, placeholder_text="Buscar processo...", height=36,
                                         fg_color=CARD_HI, border_color=CARD_HI,
                                         text_color=TEXT)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<KeyRelease>", lambda _e: self._render_processes())
        self._btn(top, "Atualizar", self._refresh_processes, height=36).pack(
            side="left", padx=(8, 0))
        self.proc_list = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.proc_list.pack(fill="both", expand=True, padx=8, pady=(0, 10))

        right = card(body, width=310)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        ctk.CTkLabel(right, text="Jogo selecionado", text_color=MUTED).pack(
            anchor="w", padx=18, pady=(18, 0))
        self.sel_label = ctk.CTkLabel(right, text="Nenhum", wraplength=270, justify="left",
                                      font=ctk.CTkFont(size=16, weight="bold"),
                                      text_color=TEXT)
        self.sel_label.pack(anchor="w", padx=18, pady=(2, 14))

        ctk.CTkLabel(right, text="O que aplicar", text_color=MUTED).pack(anchor="w", padx=18)
        for text, var in [
            ("Criar ponto de restauração", self.opt_restore),
            ("Limpar temporários", self.opt_temp),
            ("Limpar cache de DNS", self.opt_dns),
            ("Plano Alto desempenho", self.opt_power),
            ("Modo de Jogo do Windows", self.opt_gamemode),
            ("Prioridade alta no processo", self.opt_priority),
        ]:
            check(right, text, var).pack(anchor="w", padx=18, pady=5)

        self._btn(right, "OTIMIZAR JOGO", self.on_game, primary=True, height=52).pack(
            fill="x", padx=18, pady=(18, 18), side="bottom")

    def _page_cleanup(self):
        f = self._new_page("limpeza")
        self._title(f, "Limpeza", "Remove arquivos que o Windows não precisa mais")

        grid = ctk.CTkFrame(f, fg_color="transparent")
        grid.pack(fill="x", pady=(18, 0))
        items = [
            ("Arquivos temporários", "Pastas Temp do usuário e do Windows.",
             self._job_temp),
            ("Cache de DNS", "Limpa o cache de nomes de sites. Ajuda quando algum site não abre.",
             self._job_dns),
            ("Lixeira", "Esvazia a lixeira de todas as unidades.", self._job_recycle),
        ]
        for title, desc, command in items:
            c = card(grid)
            c.pack(fill="x", pady=6)
            info = ctk.CTkFrame(c, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=20, pady=16)
            ctk.CTkLabel(info, text=title, text_color=TEXT,
                         font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(info, text=desc, text_color=MUTED).pack(anchor="w")
            self._btn(c, "Executar", command, width=130).pack(side="right", padx=20)

        self._btn(f, "LIMPAR TUDO", self._job_all_cleanup, primary=True, height=48).pack(
            anchor="w", pady=(18, 0))
        self.freed_label = ctk.CTkLabel(f, text="Total liberado nesta sessão: 0 B",
                                        text_color=MUTED)
        self.freed_label.pack(anchor="w", pady=(12, 0))

    def _page_debloat(self):
        f = self._new_page("debloat")
        self._title(f, "Debloat", "Remova apps da Microsoft que você não usa")

        warn = card(f)
        warn.pack(fill="x", pady=(16, 10))
        ctk.CTkLabel(warn, text="Marque apenas o que não usa. Os apps podem ser reinstalados "
                                "pela Microsoft Store. Recomendamos criar um ponto de "
                                "restauração antes.",
                     text_color=MUTED, wraplength=900, justify="left").pack(
            anchor="w", padx=20, pady=14)

        tools = ctk.CTkFrame(f, fg_color="transparent")
        tools.pack(fill="x")
        self._btn(tools, "Marcar todos", lambda: self._set_all_debloat(True),
                  width=140, height=34).pack(side="left", padx=(0, 8))
        self._btn(tools, "Desmarcar todos", lambda: self._set_all_debloat(False),
                  width=140, height=34).pack(side="left", padx=(0, 8))
        check(tools, "Criar ponto de restauração antes", self.debloat_restore).pack(
            side="left", padx=16)

        self.debloat_list = ctk.CTkScrollableFrame(f, fg_color=CARD, corner_radius=18)
        self.debloat_list.pack(fill="both", expand=True, pady=12)
        for pkg, label in BLOAT_APPS:
            row = ctk.CTkFrame(self.debloat_list, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=2)
            check(row, f"{label}", self.debloat_vars[pkg]).pack(side="left", padx=10, pady=6)
            ctk.CTkLabel(row, text=pkg, text_color=MUTED,
                         font=ctk.CTkFont(size=11)).pack(side="right", padx=10)

        self._btn(f, "REMOVER SELECIONADOS", self.on_debloat, danger=True, height=48).pack(
            anchor="w")

    def _page_system(self):
        f = self._new_page("sistema")
        self._title(f, "Sistema", "Energia e ajustes do Windows")

        power = card(f)
        power.pack(fill="x", pady=(16, 10))
        ctk.CTkLabel(power, text="Plano de energia", text_color=TEXT,
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=20,
                                                                    pady=(18, 8))
        row = ctk.CTkFrame(power, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 18))
        for text, guid, name in [
            ("Alto desempenho", HIGH_PERF, "Alto desempenho"),
            ("Equilibrado", BALANCED, "Equilibrado"),
            ("Economia", POWER_SAVER, "Economia de energia"),
        ]:
            self._btn(row, text, lambda g=guid, n=name: self._job_power(g, n),
                      primary=(guid == HIGH_PERF), width=180).pack(side="left", padx=(0, 10))

        gm = card(f)
        gm.pack(fill="x", pady=10)
        line = ctk.CTkFrame(gm, fg_color="transparent")
        line.pack(fill="x", padx=20, pady=18)
        info = ctk.CTkFrame(line, fg_color="transparent")
        info.pack(side="left")
        ctk.CTkLabel(info, text="Modo de Jogo do Windows", text_color=TEXT,
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(info, text="Dá prioridade de recursos ao jogo em primeiro plano.",
                     text_color=MUTED).pack(anchor="w")
        ctk.CTkSwitch(line, text="", variable=self.gm_var, progress_color=PURPLE,
                      command=self._toggle_game_mode).pack(side="right")

        restore = card(f)
        restore.pack(fill="x", pady=10)
        rline = ctk.CTkFrame(restore, fg_color="transparent")
        rline.pack(fill="x", padx=20, pady=18)
        ctk.CTkLabel(rline, text="Voltar tudo ao padrão (plano Equilibrado e Modo de Jogo "
                                 "ativado)", text_color=MUTED, wraplength=640,
                     justify="left").pack(side="left")
        self._btn(rline, "Restaurar padrão", self._job_restore_defaults,
                  width=170).pack(side="right")

    def _page_log(self):
        f = self._new_page("registro")
        self._title(f, "Registro", "Tudo que o app fez nesta sessão")
        self.log_box = ctk.CTkTextbox(f, fg_color=CARD, text_color=TEXT, corner_radius=18,
                                      font=ctk.CTkFont(family="Consolas", size=12),
                                      wrap="word")
        self.log_box.pack(fill="both", expand=True, pady=(16, 10))
        self.log_box.configure(state="disabled")
        self._btn(f, "Limpar registro", self._clear_log, width=160).pack(anchor="e")

    # ----- estatísticas e lista de processos -----
    def _update_stats(self):
        if psutil is not None:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            count = len(psutil.pids())
            self.cpu_val.configure(text=f"{cpu:.0f}%")
            self.cpu_bar.set(cpu / 100)
            self.ram_val.configure(text=f"{ram:.0f}%")
            self.ram_bar.set(ram / 100)
            self.proc_count_val.configure(text=str(count))
            self.proc_count_bar.set(min(count / 400, 1.0))
        self.after(1000, self._update_stats)

    def _refresh_processes(self):
        self.process_map = list_processes()
        self._render_processes()

    def _render_processes(self):
        for btn in self.proc_buttons:
            btn.destroy()
        self.proc_buttons = []
        query = self.search_entry.get().strip().lower()
        for name, (pid, mem) in self.process_map.items():
            if query and query not in name.lower():
                continue
            btn = ctk.CTkButton(self.proc_list, text=f"{name}      {mem:.0f} MB", anchor="w",
                                height=36, corner_radius=10, fg_color="transparent",
                                hover_color=CARD_HI, text_color=TEXT,
                                command=lambda n=name, p=pid: self._select_game(n, p))
            btn.pack(fill="x", padx=6, pady=2)
            self.proc_buttons.append(btn)

    def _select_game(self, name, pid):
        self.selected = (name, pid)
        self.sel_label.configure(text=f"{name}\nPID {pid}")

    # ----- animação e eventos -----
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

    def _set_buttons(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for btn in self.action_buttons:
            btn.configure(state=state)

    def log(self, message: str):
        self.events.put(("log", message))

    def _drain(self):
        try:
            while True:
                kind, *data = self.events.get_nowait()
                if kind == "log":
                    self._append_log(data[0])
                elif kind == "stage":
                    pct, text = data
                    self.anim_target = max(self.anim_target, pct)
                    self.stage_label.configure(text=text)
                elif kind == "freed":
                    self.freed_total += data[0]
                    self.freed_label.configure(
                        text=f"Total liberado nesta sessão: {human_size(self.freed_total)}")
                elif kind == "done":
                    self.anim_done = True
                    self.anim_target = 100.0
                    self.busy = False
                    self._set_buttons(True)
                    self.stage_label.configure(text=data[0])
        except queue.Empty:
            pass
        self.after(60, self._drain)

    def _append_log(self, message: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {message}\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    # ----- execução de tarefas -----
    def _start_job(self, label: str, steps, finish_text: str):
        if self.busy:
            self.log("Aguarde a tarefa atual terminar.")
            return
        self.busy = True
        self._set_buttons(False)
        self.anim_value = 0.0
        self.anim_target = 0.0
        self.anim_done = False
        self.stage_label.configure(text=label)
        threading.Thread(target=self._run_steps, args=(steps, finish_text),
                         daemon=True).start()

    def _run_steps(self, steps, finish_text: str):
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

    def _step(self, label, fn):
        """Cria um passo para _start_job. fn deve retornar bytes liberados (ou 0)."""
        return (label, fn)

    def _do_temp(self):
        freed = clean_temp_files()
        self.log(f"Temporários: {human_size(freed)} liberados")
        return freed

    def _do_dns(self):
        self.log("Cache de DNS limpo" if flush_dns() else "Não foi possível limpar o DNS")
        return 0

    def _do_recycle(self):
        self.log("Lixeira esvaziada" if empty_recycle_bin() else "Não foi possível esvaziar a lixeira")
        return 0

    def _do_power(self, guid, name):
        def run_it():
            ok = set_power_plan(guid)
            self.log(f"Plano de energia: {name}" if ok else f"Não foi possível ativar {name}")
            return 0
        return run_it

    def _do_gamemode(self, on):
        def run_it():
            ok = set_game_mode(on)
            state = "ativado" if on else "desativado"
            self.log(f"Modo de Jogo {state}" if ok else "Não foi possível alterar o Modo de Jogo")
            return 0
        return run_it

    def _do_priority(self, pid):
        def run_it():
            _ok, msg = set_process_priority(pid)
            self.log(msg)
            return 0
        return run_it

    def _do_restore(self):
        ok = restore_point()
        self.log("Ponto de restauração criado" if ok else
                 "Não foi possível criar o ponto (talvez já exista um recente)")
        return 0

    # ----- botões -----
    def on_quick(self):
        steps = [
            self._step("Limpando temporários", self._do_temp),
            self._step("Limpando DNS", self._do_dns),
            self._step("Ativando Alto desempenho", self._do_power(HIGH_PERF, "Alto desempenho")),
        ]
        self._start_job("Otimizando o PC", steps, "PC otimizado")

    def on_game(self):
        if not self.selected:
            self.stage_label.configure(text="Escolha um jogo na lista primeiro")
            self.log("Nenhum jogo escolhido")
            return
        name, pid = self.selected
        steps = []
        if self.opt_restore.get():
            steps.append(self._step("Criando ponto de restauração", self._do_restore))
        if self.opt_temp.get():
            steps.append(self._step("Limpando temporários", self._do_temp))
        if self.opt_dns.get():
            steps.append(self._step("Limpando DNS", self._do_dns))
        if self.opt_power.get():
            steps.append(self._step("Ativando Alto desempenho",
                                    self._do_power(HIGH_PERF, "Alto desempenho")))
        if self.opt_gamemode.get():
            steps.append(self._step("Ativando Modo de Jogo", self._do_gamemode(True)))
        if self.opt_priority.get():
            steps.append(self._step(f"Prioridade alta em {name}", self._do_priority(pid)))
        self.log(f"Otimizando para {name}")
        self._start_job(f"Otimizando {name}", steps, f"{name} otimizado. Bom jogo!")

    def _job_temp(self):
        self._start_job("Limpando temporários", [self._step("Temporários", self._do_temp)],
                        "Temporários limpos")

    def _job_dns(self):
        self._start_job("Limpando DNS", [self._step("DNS", self._do_dns)], "DNS limpo")

    def _job_recycle(self):
        self._start_job("Esvaziando lixeira", [self._step("Lixeira", self._do_recycle)],
                        "Lixeira esvaziada")

    def _job_all_cleanup(self):
        steps = [
            self._step("Temporários", self._do_temp),
            self._step("DNS", self._do_dns),
            self._step("Lixeira", self._do_recycle),
        ]
        self._start_job("Limpando tudo", steps, "Limpeza concluída")

    def _job_power(self, guid, name):
        self._start_job(f"Ativando {name}",
                        [self._step(name, self._do_power(guid, name))],
                        f"Plano {name} ativo")

    def _toggle_game_mode(self):
        on = self.gm_var.get()
        self._start_job("Modo de Jogo",
                        [self._step("Modo de Jogo", self._do_gamemode(on))],
                        "Modo de Jogo atualizado")

    def _job_restore_defaults(self):
        self.gm_var.set(True)
        steps = [
            self._step("Plano Equilibrado", self._do_power(BALANCED, "Equilibrado")),
            self._step("Modo de Jogo", self._do_gamemode(True)),
        ]
        self._start_job("Restaurando padrão", steps, "Configurações padrão restauradas")

    def _set_all_debloat(self, value: bool):
        for var in self.debloat_vars.values():
            var.set(value)

    def on_debloat(self):
        selected = [(pkg, label) for pkg, label in BLOAT_APPS if self.debloat_vars[pkg].get()]
        if not selected:
            self.log("Nenhum app marcado para remover")
            return
        confirm = messagebox.askyesno(
            "Confirmar remoção",
            f"Remover {len(selected)} apps da Microsoft?\n\n"
            "Você pode reinstalar pela Microsoft Store depois.",
            parent=self,
        )
        if not confirm:
            return

        steps = []
        if self.debloat_restore.get():
            steps.append(self._step("Criando ponto de restauração", self._do_restore))
        for pkg, label in selected:
            steps.append(self._step(f"Removendo {label}", self._remove_app_step(pkg, label)))
        self.log(f"Iniciando remoção de {len(selected)} apps")
        self._start_job("Removendo apps", steps, f"{len(selected)} apps processados")

    def _remove_app_step(self, pkg, label):
        def run_it():
            remove_app(pkg)
            self.log(f"{label}: processado")
            return 0
        return run_it


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
