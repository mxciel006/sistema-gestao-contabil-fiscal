"""Interface gráfica da Automação Despesas9 (sem necessidade de CMD).

Fluxo para o colaborador:
  1. Selecionar a pasta com os arquivos do mês (export do ERP + relatórios do ERP)
  2. "Analisar arquivos"  -> mostra o que foi reconhecido, a empresa e as competências
  3. "Gerar Despesas9"    -> gera a planilha pronta, a conferência e o log
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from despesas_auto import VERSAO, pipeline, regras, util

RAIZ = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))          # arquivos empacotados (modelo)
PASTA_APP = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
             else Path(__file__).resolve().parent)                               # base, logs e configurações
MODELO = RAIZ / "modelo" / "Despesas9_modelo.xlsx"
PASTA_BASE = PASTA_APP / "base"
ARQ_CONFIG = PASTA_APP / "config.json"


def abrir(caminho: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(caminho))  # noqa: S606 - abre no Explorer/Excel
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(caminho)])
        else:
            subprocess.Popen(["xdg-open", str(caminho)])
    except OSError as exc:
        messagebox.showerror("Abrir", f"Não foi possível abrir:\n{caminho}\n\n{exc}")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Automação Despesas9 - Sistema  (v{VERSAO})")
        self.geometry("1100x720")
        self.minsize(900, 600)
        self.fila: "queue.Queue[tuple]" = queue.Queue()
        self.inventario = None
        self.resultado = None
        self.ocupado = False
        self.log_tecnico = pipeline.configurar_log_tecnico(PASTA_APP / "logs")
        cfg = self._ler_config()

        self.var_entrada = tk.StringVar(value=cfg.get("entrada", ""))
        self.var_saida = tk.StringVar(value=cfg.get("saida", ""))
        self.var_empresa = tk.StringVar()
        self.var_fiscal = tk.BooleanVar(value=cfg.get("segregar_fiscal", True))
        self.var_lancados = tk.BooleanVar(value=cfg.get("segregar_lancados", True))
        self.var_manter = tk.BooleanVar(value=cfg.get("manter_preenchidos", True))
        self.var_banco = tk.BooleanVar(value=cfg.get("credito_banco_sem_fornecedor", True))
        self.var_status = tk.StringVar(value="Selecione a pasta com os arquivos do mês e clique em 'Analisar arquivos'.")
        self._montar()
        self.after(150, self._consumir_fila)

    # ------------------------------------------------------------------ layout
    def _montar(self):
        pad = {"padx": 8, "pady": 4}
        topo = ttk.LabelFrame(self, text="1. Pastas")
        topo.pack(fill="x", **pad)
        for linha, (rot, var, cmd) in enumerate((
                ("Arquivos do mês (ERP + ERP):", self.var_entrada, self._escolher_entrada),
                ("Pasta de saída (opcional):", self.var_saida, self._escolher_saida))):
            ttk.Label(topo, text=rot, width=32).grid(row=linha, column=0, sticky="w", padx=6, pady=3)
            ttk.Entry(topo, textvariable=var).grid(row=linha, column=1, sticky="ew", padx=6, pady=3)
            ttk.Button(topo, text="Selecionar...", command=cmd).grid(row=linha, column=2, padx=6, pady=3)
        topo.columnconfigure(1, weight=1)

        meio = ttk.LabelFrame(self, text="2. Arquivos reconhecidos")
        meio.pack(fill="both", expand=True, **pad)
        cols = ("arquivo", "tipo", "empresa", "periodo", "detalhe")
        self.tree = ttk.Treeview(meio, columns=cols, show="headings", height=8)
        for c, t, w in zip(cols, ("Arquivo", "Tipo identificado", "Empresa / CNPJ", "Período", "Detalhe"),
                           (300, 120, 300, 170, 300)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(meio, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        sb.pack(side="left", fill="y", pady=6)

        opc = ttk.LabelFrame(self, text="3. Empresa, competência e regras")
        opc.pack(fill="x", **pad)
        ttk.Label(opc, text="Empresa:").grid(row=0, column=0, sticky="w", padx=6)
        self.cb_empresa = ttk.Combobox(opc, textvariable=self.var_empresa, state="readonly", width=60)
        self.cb_empresa.grid(row=0, column=1, sticky="w", padx=6, pady=3)
        ttk.Label(opc, text="Competências:").grid(row=1, column=0, sticky="nw", padx=6)
        self.lb_comp = tk.Listbox(opc, selectmode="multiple", height=3, exportselection=False, width=20)
        self.lb_comp.grid(row=1, column=1, sticky="w", padx=6, pady=3)
        chk = ttk.Frame(opc)
        chk.grid(row=0, column=2, rowspan=2, sticky="w", padx=20)
        ttk.Checkbutton(chk, text="Segregar parcelas cuja NF já está nas Entradas (Fiscal) - evita despesa em duplicidade",
                        variable=self.var_fiscal).pack(anchor="w")
        ttk.Checkbutton(chk, text="Segregar parcelas que já existem nos Lançamentos do ERP - evita reimportação",
                        variable=self.var_lancados).pack(anchor="w")
        ttk.Checkbutton(chk, text="Manter DÉBITO/CRÉDITO já digitados na planilha (não recalcular)",
                        variable=self.var_manter).pack(anchor="w")
        ttk.Checkbutton(chk, text="Sem conta de fornecedor: creditar o banco do pagamento (marca para revisão)",
                        variable=self.var_banco).pack(anchor="w")

        bot = ttk.Frame(self)
        bot.pack(fill="x", **pad)
        self.bt_analisar = ttk.Button(bot, text="Analisar arquivos", command=self._analisar)
        self.bt_analisar.pack(side="left", padx=4)
        self.bt_gerar = ttk.Button(bot, text="Gerar Despesas9", command=self._gerar, state="disabled")
        self.bt_gerar.pack(side="left", padx=4)
        self.bt_saida = ttk.Button(bot, text="Abrir pasta de saída", command=self._abrir_saida, state="disabled")
        self.bt_saida.pack(side="left", padx=4)
        self.bt_conf = ttk.Button(bot, text="Abrir conferência", command=self._abrir_conferencia, state="disabled")
        self.bt_conf.pack(side="left", padx=4)
        ttk.Button(bot, text="Base de conhecimento (De-Para)", command=self._abrir_base).pack(side="right", padx=4)

        self.prog = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.prog.pack(fill="x", padx=10)
        ttk.Label(self, textvariable=self.var_status, anchor="w").pack(fill="x", padx=10, pady=(2, 0))
        frm_log = ttk.LabelFrame(self, text="Andamento")
        frm_log.pack(fill="both", expand=True, **pad)
        self.txt = tk.Text(frm_log, height=10, wrap="word", font=("Consolas", 9))
        sb2 = ttk.Scrollbar(frm_log, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb2.set, state="disabled")
        self.txt.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        sb2.pack(side="left", fill="y", pady=6)

    # ------------------------------------------------------------------ utilidades de UI
    def _ler_config(self) -> dict:
        try:
            return json.loads(ARQ_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _salvar_config(self):
        cfg = {"entrada": self.var_entrada.get(), "saida": self.var_saida.get(),
               "segregar_fiscal": self.var_fiscal.get(), "segregar_lancados": self.var_lancados.get(),
               "manter_preenchidos": self.var_manter.get(), "credito_banco_sem_fornecedor": self.var_banco.get()}
        try:
            ARQ_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _log(self, msg: str):
        self.txt.configure(state="normal")
        self.txt.insert("end", msg + "\n")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _progresso_thread(self, msg, frac=None):
        self.fila.put(("prog", msg, frac))

    def _consumir_fila(self):
        try:
            while True:
                item = self.fila.get_nowait()
                tipo = item[0]
                if tipo == "prog":
                    _t, msg, frac = item
                    self.var_status.set(msg)
                    self._log(msg)
                    if frac is not None:
                        self.prog["value"] = frac * 100
                elif tipo == "inventario":
                    self._mostrar_inventario(item[1])
                elif tipo == "resultado":
                    self._mostrar_resultado(item[1])
                elif tipo == "erro":
                    self._fim_ocupado()
                    self.var_status.set("Erro - veja a mensagem.")
                    self._log("ERRO: " + item[1])
                    messagebox.showerror("Automação Despesas9", item[1] + f"\n\nLog técnico: {self.log_tecnico}")
        except queue.Empty:
            pass
        self.after(150, self._consumir_fila)

    def _inicio_ocupado(self):
        self.ocupado = True
        for b in (self.bt_analisar, self.bt_gerar):
            b.configure(state="disabled")
        self.config(cursor="watch")

    def _fim_ocupado(self):
        self.ocupado = False
        self.bt_analisar.configure(state="normal")
        self.bt_gerar.configure(state="normal" if self.inventario else "disabled")
        self.config(cursor="")

    def _escolher_entrada(self):
        p = filedialog.askdirectory(title="Pasta com os arquivos do mês", initialdir=self.var_entrada.get() or None)
        if p:
            self.var_entrada.set(p)
            self.inventario = None
            self.bt_gerar.configure(state="disabled")

    def _escolher_saida(self):
        p = filedialog.askdirectory(title="Pasta de saída", initialdir=self.var_saida.get() or None)
        if p:
            self.var_saida.set(p)

    def _pasta_saida(self) -> Path:
        s = self.var_saida.get().strip()
        return Path(s) if s else Path(self.var_entrada.get()) / "Saida_Automacao"

    # ------------------------------------------------------------------ ações
    def _analisar(self):
        if self.ocupado:
            return
        pasta = self.var_entrada.get().strip()
        if not pasta or not Path(pasta).is_dir():
            messagebox.showwarning("Automação Despesas9", "Selecione uma pasta de entrada válida.")
            return
        self._salvar_config()
        self._inicio_ocupado()
        self.tree.delete(*self.tree.get_children())
        self.prog["value"] = 0

        def tarefa():
            try:
                saida = self._pasta_saida()
                inv = pipeline.inventariar(Path(pasta), self._progresso_thread)
                inv.arquivos = [a for a in inv.arquivos if saida not in a.caminho.parents]
                self.fila.put(("inventario", inv))
            except Exception as exc:  # noqa: BLE001
                self.fila.put(("erro", pipeline.mensagem_amigavel(exc)))
        threading.Thread(target=tarefa, daemon=True).start()

    def _mostrar_inventario(self, inv):
        self.inventario = inv
        self._fim_ocupado()
        for a in inv.arquivos:
            if a.tipo == "DESPESAS":
                d = a.dados
                det = f"{len(d.linhas)} linhas | colunas DÉBITO/CRÉDITO: " + \
                      ("sim" if d.idx("DEBITO") is not None else "não")
            elif a.tipo == "IGNORADO":
                det = a.motivo
            else:
                n = len(a.dados) if a.dados is not None else 0
                det = f"{n} registros"
            emp = f"{a.cabecalho.empresa} {util.formata_cnpj(a.cabecalho.cnpj)}".strip() or "-"
            self.tree.insert("", "end", values=(a.caminho.name, a.tipo, emp, a.cabecalho.periodo_txt or "-", det))
        emps = inv.empresas
        salvas = {c: n for c, n in pipeline.empresas_na_base(PASTA_BASE).items() if c not in emps}
        self.cb_empresa["values"] = ([f"{util.formata_cnpj(c)} - {n}" for c, n in emps.items()] +
                                     [f"{util.formata_cnpj(c)} - {n} (base salva)" for c, n in salvas.items()])
        if emps or salvas:
            self.cb_empresa.current(0)
        self.lb_comp.delete(0, "end")
        comps = inv.competencias
        for c in comps:
            self.lb_comp.insert("end", c)
        if comps:
            self.lb_comp.select_set(0, "end")
        self.prog["value"] = 0
        if not emps and not salvas:
            msg = ("Nenhum relatório do ERP com CNPJ foi encontrado (Balancete, Lançamentos ou Entradas) e não há "
                   "base salva. No primeiro uso inclua ao menos o Balancete da empresa.")
            self.var_status.set(msg)
            messagebox.showwarning("Automação Despesas9", msg)
            self.bt_gerar.configure(state="disabled")
            return
        if not emps:
            messagebox.showinfo("Automação Despesas9", "Nenhum relatório do ERP na pasta: será usado o plano de "
                                "contas salvo na base da empresa selecionada. Sem Lançamentos/Entradas, a verificação "
                                "de duplicidade e o cruzamento com o Fiscal não serão feitos.")
        if len(emps) > 1:
            messagebox.showinfo("Automação Despesas9", "A pasta tem relatórios de mais de uma empresa. Confira a empresa "
                                "selecionada: apenas os arquivos dela serão usados (isolamento por CNPJ).")
        self.var_status.set(f"{len(inv.arquivos)} item(ns) analisado(s). Confira e clique em 'Gerar Despesas9'.")

    def _gerar(self):
        if self.ocupado or not self.inventario:
            return
        sel = self.var_empresa.get()
        cnpj = util.so_digitos(sel.split(" - ")[0]) if sel else None
        comps = [self.lb_comp.get(i) for i in self.lb_comp.curselection()]
        if not comps:
            messagebox.showwarning("Automação Despesas9", "Selecione ao menos uma competência.")
            return
        op = regras.Opcoes(segregar_fiscal=self.var_fiscal.get(), segregar_lancados=self.var_lancados.get(),
                           manter_preenchidos=self.var_manter.get(), credito_banco_sem_fornecedor=self.var_banco.get())
        self._salvar_config()
        self._inicio_ocupado()
        inv = self.inventario
        saida = self._pasta_saida()

        def tarefa():
            try:
                res = pipeline.processar(inv, saida, PASTA_BASE, MODELO, cnpj, comps, op, self._progresso_thread)
                self.fila.put(("resultado", res))
            except Exception as exc:  # noqa: BLE001
                self.fila.put(("erro", pipeline.mensagem_amigavel(exc)))
        threading.Thread(target=tarefa, daemon=True).start()

    def _mostrar_resultado(self, res):
        self.resultado = res
        self._fim_ocupado()
        self.bt_saida.configure(state="normal")
        self.bt_conf.configure(state="normal" if res.competencias else "disabled")
        linhas = [f"Empresa: {res.empresa} ({util.formata_cnpj(res.cnpj)})"]
        for c in res.competencias:
            linhas += [
                f"\nCompetência {c.competencia}: {c.linhas} parcelas (R$ {c.total_origem:,.2f})",
                f"  Para importar: {c.importar} parcelas - R$ {c.total_importar:,.2f}",
                f"  Segregadas:    {c.segregadas} parcelas - R$ {c.total_segregado:,.2f}",
                f"  Batimento: {'OK' if c.batimento_ok else 'DIVERGENTE'}",
                f"  Contas: OK {c.ok} | REVISAR {c.revisar} (laranja) | PENDENTE {c.pendente}"]
        for a in res.avisos:
            linhas.append("AVISO: " + a)
        texto = "\n".join(linhas)
        self._log(texto)
        self.var_status.set("Concluído. Abra a conferência para revisar os itens sinalizados.")
        messagebox.showinfo("Automação Despesas9 - concluído", texto)

    def _abrir_saida(self):
        if self.resultado and self.resultado.pasta_saida:
            abrir(self.resultado.pasta_saida)

    def _abrir_conferencia(self):
        if self.resultado and self.resultado.competencias:
            abrir(self.resultado.competencias[-1].arquivo_conferencia)

    def _abrir_base(self):
        PASTA_BASE.mkdir(parents=True, exist_ok=True)
        abrir(PASTA_BASE)


if __name__ == "__main__":
    App().mainloop()
