# HikTimeSimpleGUI.py
# -*- coding: utf-8 -*-
import os
import csv
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import xml.etree.ElementTree as ET

import requests
from requests.auth import HTTPDigestAuth
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULT_TIMEOUT = 8

# --------------------- Funções utilitárias ---------------------
def read_ips(path):
    """Lê IPs do TXT (ignora linhas vazias ou começando com #)."""
    ips = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            ips.append(s)
    return ips

def extract(xml_text, tag):
    """Extrai o valor de uma tag ignorando namespaces."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""
    for el in root.iter():
        if el.tag.endswith(tag):
            return (el.text or "").strip()
    return ""

def fetch_time(host, auth, timeout=DEFAULT_TIMEOUT):
    """
    Tenta GET /ISAPI/System/time em HTTPS; se falhar, tenta HTTP.
    'host' pode ser 'IP' ou 'IP:porta'.
    Retorna dict: status, localTime, timeMode, timeZone, url, error
    """
    result = {
        "status": None, "localTime": "", "timeMode": "", "timeZone": "",
        "url": "", "error": ""
    }
    for scheme in ("https", "http"):
        url = f"{scheme}://{host}/ISAPI/System/time"
        try:
            r = requests.get(url, auth=auth, verify=False, timeout=timeout)
            result["url"] = url
            if r.status_code == 200 and r.text:
                result["status"]    = 200
                result["localTime"] = extract(r.text, "localTime")
                result["timeMode"]  = extract(r.text, "timeMode")
                result["timeZone"]  = extract(r.text, "timeZone")
                return result
            else:
                result["status"] = r.status_code
                result["error"]  = f"HTTP {r.status_code}"
        except Exception as e:
            result["status"] = "Erro"
            result["error"]  = str(e)
            # tenta o próximo scheme
            continue
    return result

# --------------------- Worker em background ---------------------
def worker(params, qlog, qprog, qdone):
    """
    Executa a verificação em thread separada:
      - Lê o TXT de IPs
      - Consulta cada IP
      - Grava CSV ou TXT com o resultado
    params: dict com keys: txt, output, outfmt, user, pwd, timeout
    Filas: qlog (mensagens), qprog (progress), qdone (finalização)
    """
    try:
        txt_path = params["txt"]
        out_path = params["output"]
        outfmt   = params["outfmt"]  # 'CSV' ou 'TXT'
        user     = params["user"]
        pwd      = params["pwd"]
        timeout  = int(params["timeout"])
        qlog.put(f"[INFO] Lendo IPs de: {txt_path}")

        try:
            ips = read_ips(txt_path)
        except FileNotFoundError:
            qlog.put("[ERRO] Arquivo de IPs não encontrado.")
            qdone.put("[FALHA] Arquivo de IPs não encontrado.")
            return
        except Exception as e:
            qlog.put(f"[ERRO] Falha ao ler IPs: {e}")
            qdone.put("[FALHA] Erro lendo IPs.")
            return

        if not ips:
            qlog.put("[AVISO] Nenhum IP válido no arquivo.")
            qdone.put("[OK] Nada para processar (0 IPs).")
            return

        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

        # Preparar saída
        if outfmt == "CSV":
            fout = open(out_path, "w", encoding="utf-8", newline="")
            writer = csv.writer(fout)
            writer.writerow(["IP", "Status", "Hora(localTime)", "timeMode", "timeZone", "URLConsultada", "Erro"])
        else:
            fout = open(out_path, "w", encoding="utf-8", newline="")
            fout.write("IP\tStatus\tHora(localTime)\ttimeMode\ttimeZone\tURLConsultada\tErro\n")

        auth = HTTPDigestAuth(user, pwd)
        total = len(ips)
        ok = 0

        for idx, ip in enumerate(ips, start=1):
            res = fetch_time(ip, auth, timeout=timeout)
            status = res["status"]
            if status == 200:
                ok += 1
            linha = [
                ip,
                status,
                res["localTime"] or "-",
                res["timeMode"]  or "-",
                res["timeZone"]  or "-",
                res["url"],
                res["error"]
            ]

            if outfmt == "CSV":
                writer.writerow(linha)
            else:
                fout.write("\t".join(str(x) for x in linha) + "\n")

            qlog.put(f"{idx}/{total} | {ip} -> {status} | {linha[2]} | {linha[3]} | {linha[4]}")
            qprog.put((idx, total))

        fout.close()
        qlog.put(f"[INFO] Concluído: {ok}/{total} com sucesso.")
        qlog.put(f"[INFO] Arquivo gerado: {out_path}")
        qdone.put("[OK] Finalizado.")
    except Exception as e:
        qlog.put(f"[ERRO] {e}")
        qdone.put("[FALHA] Execução interrompida.")

# --------------------- GUI ---------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Check Camera Time (Hikvision ISAPI)")
        self.geometry("760x520")
        self.minsize(740, 500)

        self._build_ui()

        self.qlog = queue.Queue()
        self.qprog = queue.Queue()
        self.qdone = queue.Queue()
        self.worker_thread = None
        self.after(100, self._poll_queues)

    def _build_ui(self):
        pad = {"padx": 8, "pady": 6}

        frm = ttk.Frame(self)
        frm.pack(fill="x", **pad)

        # Linha 1: TXT de IPs
        ttk.Label(frm, text="TXT de IPs:").grid(row=0, column=0, sticky="w")
        self.var_txt = tk.StringVar()
        ttk.Entry(frm, textvariable=self.var_txt, width=60).grid(row=0, column=1, sticky="we", padx=5)
        ttk.Button(frm, text="Procurar…", command=self._choose_txt).grid(row=0, column=2, sticky="e")

        # Linha 2: Arquivo de saída e formato
        ttk.Label(frm, text="Saída:").grid(row=1, column=0, sticky="w")
        self.var_out = tk.StringVar(value=os.path.join(os.getcwd(), "resultado_horas.csv"))
        ttk.Entry(frm, textvariable=self.var_out, width=60).grid(row=1, column=1, sticky="we", padx=5)

        self.var_fmt = tk.StringVar(value="CSV")
        fmt = ttk.Combobox(frm, textvariable=self.var_fmt, values=["CSV", "TXT"], state="readonly", width=6)
        fmt.grid(row=1, column=2, sticky="w")
        fmt.bind("<<ComboboxSelected>>", self._sync_extension)

        ttk.Button(frm, text="Salvar como…", command=self._choose_out).grid(row=1, column=3, sticky="e", padx=(5,0))

        # Linha 3: Credenciais
        ttk.Label(frm, text="Usuário:").grid(row=2, column=0, sticky="w")
        self.var_user = tk.StringVar(value="admin")
        ttk.Entry(frm, textvariable=self.var_user, width=20).grid(row=2, column=1, sticky="w", padx=5)

        ttk.Label(frm, text="Senha:").grid(row=2, column=2, sticky="e")
        self.var_pwd = tk.StringVar()
        ttk.Entry(frm, textvariable=self.var_pwd, width=20, show="*").grid(row=2, column=3, sticky="w")

        # Linha 4: Timeout
        ttk.Label(frm, text="Timeout (s):").grid(row=3, column=0, sticky="w")
        self.var_timeout = tk.StringVar(value=str(DEFAULT_TIMEOUT))
        ttk.Entry(frm, textvariable=self.var_timeout, width=8).grid(row=3, column=1, sticky="w", padx=5)

        # Botões
        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.btn_exec = ttk.Button(btns, text="Executar", command=self._on_exec)
        self.btn_exec.pack(side="left")
        ttk.Button(btns, text="Abrir pasta de saída", command=self._open_out_dir).pack(side="left", padx=8)

        # Progresso
        prog = ttk.Frame(self)
        prog.pack(fill="x", **pad)
        self.var_prog = tk.StringVar(value="Pronto.")
        ttk.Label(prog, textvariable=self.var_prog).pack(anchor="w")
        self.pbar = ttk.Progressbar(prog, mode="determinate", value=0, maximum=100)
        self.pbar.pack(fill="x")

        # Log
        logf = ttk.Frame(self)
        logf.pack(fill="both", expand=True, **pad)
        ttk.Label(logf, text="Log:").pack(anchor="w")
        self.txt = tk.Text(logf, height=18, wrap="word")
        self.txt.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(self.txt, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)

    def _sync_extension(self, *_):
        """Sincroniza extensão do arquivo conforme formato selecionado."""
        path = self.var_out.get().strip()
        fmt = self.var_fmt.get()
        if not path:
            return
        base, ext = os.path.splitext(path)
        new_ext = ".csv" if fmt == "CSV" else ".txt"
        if ext.lower() != new_ext:
            self.var_out.set(base + new_ext)

    def _choose_txt(self):
        path = filedialog.askopenfilename(
            title="Selecione o TXT com IPs",
            filetypes=[("Texto", "*.txt"), ("Todos os arquivos", "*.*")]
        )
        if path:
            self.var_txt.set(path)

    def _choose_out(self):
        fmt = self.var_fmt.get()
        defext = ".csv" if fmt == "CSV" else ".txt"
        path = filedialog.asksaveasfilename(
            title="Salvar resultado como",
            defaultextension=defext,
            filetypes=[("CSV", "*.csv"), ("TXT", "*.txt"), ("Todos os arquivos", "*.*")]
        )
        if path:
            self.var_out.set(path)

    def _open_out_dir(self):
        out = self.var_out.get().strip() or os.getcwd()
        folder = out if os.path.isdir(out) else os.path.dirname(out) or "."
        try:
            os.startfile(folder)
        except Exception:
            messagebox.showinfo("Info", f"Pasta: {folder}")

    def _append_log(self, msg):
        self.txt.insert("end", msg + "\n")
        self.txt.see("end")

    def _on_exec(self):
        # validações
        if not self.var_txt.get().strip():
            messagebox.showwarning("Atenção", "Selecione o TXT com os IPs.")
            return
        if not os.path.isfile(self.var_txt.get().strip()):
            messagebox.showwarning("Atenção", "Arquivo TXT não encontrado.")
            return
        if not self.var_user.get().strip():
            messagebox.showwarning("Atenção", "Informe o usuário.")
            return
        if not self.var_out.get().strip():
            messagebox.showwarning("Atenção", "Informe o arquivo de saída.")
            return

        self.btn_exec.configure(state="disabled")
        self.pbar["value"] = 0
        self.var_prog.set("Executando…")
        self.txt.delete("1.0", "end")

        params = {
            "txt": self.var_txt.get().strip(),
            "output": self.var_out.get().strip(),
            "outfmt": self.var_fmt.get(),
            "user": self.var_user.get().strip(),
            "pwd": self.var_pwd.get(),
            "timeout": self.var_timeout.get() or str(DEFAULT_TIMEOUT),
        }
        self.worker_thread = threading.Thread(target=worker, args=(params, self.qlog, self.qprog, self.qdone), daemon=True)
        self.worker_thread.start()

    def _poll_queues(self):
        # log
        try:
            while True:
                msg = self.qlog.get_nowait()
                self._append_log(msg)
        except queue.Empty:
            pass

        # progresso
        try:
            while True:
                cur, total = self.qprog.get_nowait()
                perc = 0 if total == 0 else int((cur/total)*100)
                self.pbar["value"] = perc
                self.var_prog.set(f"Progresso: {cur}/{total} ({perc}%)")
        except queue.Empty:
            pass

        # done
        try:
            while True:
                msg = self.qdone.get_nowait()
                self._append_log(msg)
                self.var_prog.set(msg)
                self.btn_exec.configure(state="normal")
        except queue.Empty:
            pass

        self.after(100, self._poll_queues)

if __name__ == "__main__":
    App().mainloop()
