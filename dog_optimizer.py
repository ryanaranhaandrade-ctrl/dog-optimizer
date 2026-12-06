"""
Dog Optimizer - otimizador simples para Windows.

O que ele faz (tudo transparente e reversível):
  * Limpa arquivos temporários (somente arquivos, nunca apps ou documentos)
  * Limpa o cache de DNS
  * Ativa o plano de energia "Alto desempenho" (e volta ao "Equilibrado")
  * Dá prioridade ALTA ao processo do jogo que você escolher

Ele NÃO mata processos sozinho, NÃO mexe no registro e NÃO desativa antivírus.
"""

import ctypes
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk

try:
    import psutil
except ImportError:  # o app abre mesmo sem psutil, só não lista processos
    psutil = None


APP_NAME = "Dog Optimizer"
VERSION = "1.0.0"

# Paleta preto + roxo
BG = "#0A0A0F"
PANEL = "#14141D"
PANEL_2 = "#1D1D2A"
PURPLE = "#A855F7"
PURPLE_HOVER = "#C084FC"
PURPLE_DARK = "#6B21A8"
TEXT = "#F5F3FF"
MUTED = "#8E88A3"
OK = "#34D399"
WARN = "#FBBF24"

HIGH_PERF_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"

IS_WINDOWS = sys.platform.startswith("win")
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0  # esconde a janela do cmd


def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_cmd(args: list[str]) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            creationflags=NO_WINDOW,
            timeout=60,
        )
        return result.returncode == 0, (result.stdout + result.stderr).strip()
    except Exception as exc:
        return False, str(exc)


def temp_dirs() -> list[str]:
    dirs = {tempfile.gettempdir()}
    for var in ("TEMP", "TMP"):
        value = os.environ.get(var)
        if value:
            dirs.add(value)
    if IS_WINDOWS:
        dirs.add(os.path.expandvars(r"%WINDIR%\Temp"))
    return [d for d in dirs if d and os.path.isdir(d)]


def clean_temp_files(log) -> int:
    """Apaga arquivos temporários. Retorna quantos bytes foram liberados."""
    freed = 0
    removed = 0
    for folder in temp_dirs():
        for root, _dirs, files in os.walk(folder, topdown=False):
            for name in files:
                path = os.path.join(root, name)
                try:
                    size = os.path.getsize(path)
                    os.remove(path)
                    freed += size
                    removed += 1
                except (OSError, PermissionError):
                    # arquivo em uso: ignora, é o comportamento esperado
                    continue
    log(f"Temporários removidos: {removed} arquivos")
    return freed


def flush_dns(log) -> None:
    ok, _ = run_cmd(["ipconfig", "/flushdns"])
    log("Cache de DNS limpo" if ok else "Não foi possível limpar o DNS")


def get_active_plan_guid() -> str | None:
    ok, out = run_cmd(["powercfg", "/getactivescheme"])
    if not ok:
        return None
    for token in out.split():
        if len(token) == 36 and token.count("-") == 4:
            return token.lower()
    return None


def set_high_performance(log) -> bool:
    ok, _ = run_cmd(["powercfg", "/setactive", HIGH_PERF_GUID])
    if not ok:
        # Em alguns notebooks o plano "Alto desempenho" fica oculto.
        ok_dup, out = run_cmd(["powercfg", "/duplicatescheme", HIGH_PERF_GUID])
        if ok_dup:
            new_guid = out.split()[-1].strip() if out else ""
            ok, _ = run_cmd(["powercfg", "/setactive", new_guid])
    log("Plano de energia: Alto desempenho" if ok else "Não foi possível ativar Alto desempenho")
    return ok


def set_balanced(log) -> None:
    ok, _ = run_cmd(["powercfg", "/setactive", BALANCED_GUID])
    log("Plano de energia restaurado: Equilibrado" if ok else "Não foi possível restaurar o plano")


def set_process_priority(pid: int, log) -> bool:
    if psutil is None:
        log("Instale o psutil para ajustar a prioridade do jogo")
        return False
    try:
        proc = psutil.Process(pid)
        proc.nice(psutil.HIGH_PRIORITY_CLASS if IS_WINDOWS else -10)
        log(f"Prioridade ALTA aplicada ao processo {proc.name()} (PID {pid})")
        return True
    except psutil.AccessDenied:
        log("Acesso negado: abra o Dog Optimizer como administrador")
    except psutil.NoSuchProcess:
        log("O processo escolhido não está mais aberto")
    except Exception as exc:
        log(f"Erro ao ajustar prioridade: {exc}")
    return False


def list_processes() -> dict[str, int]:
    """Retorna {nome_do_processo: pid} dos processos com maior uso de memória."""
    if psutil is None:
        return {}
    found: dict[str, tuple[int, int]] = {}
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            name = proc.info["name"] or ""
            mem = proc.info["memory_info"].rss if proc.info["memory_info"] else 0
            if not name or name.lower() in ("system", "system idle process"):
                continue
            if name not in found or mem > found[name][1]:
                found[name] = (proc.info["pid"], mem)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    ordered = sorted(found.items(), key=lambda kv: kv[1][1], reverse=True)
    return {name: pid for name, (pid, _mem) in ordered[:80]}


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


class DogOptimizerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("720x560")
        self.minsize(640, 500)
        self.configure(bg=BG)

        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.process_map: dict[str, int] = {}

        self._build_style()
        self._build_ui()
        self._refresh_processes()
        self.after(100, self._drain_events)

        if IS_WINDOWS and not is_admin():
            self.log("Dica: execute como administrador para resultados completos")
        if psutil is None:
            self.log("Aviso: psutil não instalado (pip install psutil)")

    # ---------- visual ----------
    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Dog.Horizontal.TProgressbar",
                        troughcolor=PANEL_2, background=PURPLE, bordercolor=PANEL_2,
                        lightcolor=PURPLE, darkcolor=PURPLE)
        style.configure("Dog.TCombobox", fieldbackground=PANEL_2, background=PANEL_2,
                        foreground=TEXT, arrowcolor=PURPLE_HOVER, bordercolor=PANEL_2)
        self.option_add("*TCombobox*Listbox.background", PANEL_2)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", PURPLE_DARK)

    def _button(self, parent, text, command, primary=False) -> tk.Button:
        bg = PURPLE if primary else PANEL_2
        fg = "#FFFFFF" if primary else TEXT
        hover = PURPLE_HOVER if primary else "#2A2A3A"
        btn = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                        activebackground=hover, activeforeground=fg,
                        relief="flat", bd=0, padx=16, pady=10,
                        font=("Segoe UI", 10, "bold"), cursor="hand2")
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover) if btn["state"] != "disabled" else None)
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        btn._base_bg = bg
        return btn

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=24, pady=(20, 8))

        logo = tk.Canvas(header, width=56, height=56, bg=BG, highlightthickness=0)
        logo.pack(side="left")
        logo.create_oval(4, 4, 52, 52, fill=PURPLE_DARK, outline=PURPLE, width=2)
        logo.create_text(28, 29, text="D", fill=TEXT, font=("Segoe UI", 20, "bold"))

        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", padx=14)
        tk.Label(titles, text=APP_NAME, bg=BG, fg=TEXT,
                 font=("Segoe UI", 20, "bold")).pack(anchor="w")
        tk.Label(titles, text="Prepare seu PC antes de jogar", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(anchor="w")

        card = tk.Frame(self, bg=PANEL, highlightbackground=PANEL_2, highlightthickness=1)
        card.pack(fill="x", padx=24, pady=8)
        self.status_var = tk.StringVar(value="Pronto para otimizar")
        tk.Label(card, textvariable=self.status_var, bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=18, pady=(14, 6))
        self.progress = ttk.Progressbar(card, style="Dog.Horizontal.TProgressbar",
                                        mode="determinate", maximum=100)
        self.progress.pack(fill="x", padx=18, pady=(0, 14))

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", padx=24, pady=8)
        self.btn_optimize = self._button(buttons, "Otimizar PC", self.on_optimize, primary=True)
        self.btn_optimize.pack(side="left")
        self.btn_game = self._button(buttons, "Modo jogo", self.on_game_mode)
        self.btn_game.pack(side="left", padx=10)
        self.btn_restore = self._button(buttons, "Restaurar padrão", self.on_restore)
        self.btn_restore.pack(side="left")

        game_row = tk.Frame(self, bg=BG)
        game_row.pack(fill="x", padx=24, pady=(8, 4))
        tk.Label(game_row, text="Processo do jogo:", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(side="left")
        self.process_var = tk.StringVar()
        self.process_box = ttk.Combobox(game_row, textvariable=self.process_var,
                                        style="Dog.TCombobox", width=36, state="normal")
        self.process_box.pack(side="left", padx=8)
        self._button(game_row, "Atualizar", self._refresh_processes).pack(side="left")

        log_frame = tk.Frame(self, bg=PANEL, highlightbackground=PANEL_2, highlightthickness=1)
        log_frame.pack(fill="both", expand=True, padx=24, pady=(10, 8))
        self.log_text = tk.Text(log_frame, bg=PANEL, fg=TEXT, relief="flat", bd=0,
                                font=("Consolas", 10), height=10, wrap="word",
                                insertbackground=TEXT, padx=12, pady=10)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")
        self.log_text.tag_configure("ok", foreground=OK)
        self.log_text.tag_configure("warn", foreground=WARN)

        footer = tk.Label(self, text=f"v{VERSION}  •  Nenhum processo é encerrado automaticamente",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        footer.pack(pady=(0, 10))

    # ---------- helpers ----------
    def log(self, message: str) -> None:
        self.events.put(("log", message))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for btn in (self.btn_optimize, self.btn_game, self.btn_restore):
            btn.configure(state=state)
        if not busy:
            self.progress["value"] = 100

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "status":
                    self.status_var.set(payload)
                elif kind == "progress":
                    self.progress["value"] = payload
                elif kind == "busy":
                    self._set_busy(payload)
        except queue.Empty:
            pass
        self.after(100, self._drain_events)

    def _append_log(self, message: str) -> None:
        tag = "ok" if message.startswith(("Plano", "Temporários", "Cache", "Prioridade")) else ""
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"› {message}\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _refresh_processes(self) -> None:
        self.process_map = list_processes()
        self.process_box["values"] = list(self.process_map.keys())

    def _run_in_thread(self, job) -> None:
        if self.busy:
            return
        self.events.put(("busy", True))
        threading.Thread(target=job, daemon=True).start()

    def _finish(self, status: str) -> None:
        self.events.put(("status", status))
        self.events.put(("busy", False))

    # ---------- actions ----------
    def on_optimize(self) -> None:
        def job():
            self.events.put(("status", "Otimizando..."))
            self.events.put(("progress", 10))
            freed = clean_temp_files(self.log)
            self.events.put(("progress", 45))
            self.log(f"Espaço liberado: {human_size(freed)}")
            flush_dns(self.log)
            self.events.put(("progress", 75))
            set_high_performance(self.log)
            self.log("Otimização concluída")
            self._finish("Otimização concluída")

        self._run_in_thread(job)

    def on_game_mode(self) -> None:
        pick = self.process_var.get().strip()
        pid = self.process_map.get(pick) if pick else None

        def job():
            self.events.put(("status", "Preparando para jogar..."))
            self.events.put(("progress", 20))
            set_high_performance(self.log)
            self.events.put(("progress", 60))
            if pid is not None:
                set_process_priority(pid, self.log)
            elif pick:
                self.log("Processo não encontrado. Clique em Atualizar e escolha de novo.")
            else:
                self.log("Nenhum processo escolhido: só o plano de energia foi ajustado")
            self.log("Modo jogo ativo")
            self._finish("Modo jogo ativo")

        self._run_in_thread(job)

    def on_restore(self) -> None:
        def job():
            self.events.put(("status", "Restaurando..."))
            self.events.put(("progress", 50))
            set_balanced(self.log)
            self._finish("Configurações padrão restauradas")

        self._run_in_thread(job)


def main() -> None:
    app = DogOptimizerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
