#!/usr/bin/env python3
"""Exporta os dados públicos do PDV TCG (DeckHub PDV) para arquivos do site.

Duas fontes possíveis:

  1) Banco direto (recomendado; não precisa do PDV aberto):
       python3 exportar_site.py --db "C:/PDV/dados/pdv.db" --out site_dados
     Também funciona com um backup diário: dados/backups/pdv-AAAA-MM-DD.db

  2) API local do PDV em execução (http://localhost:8787):
       python3 exportar_site.py --api http://localhost:8787 --login dono --out site_dados
     (a senha é pedida no terminal ou lida da variável PDV_SENHA)

Opcional: --cartas data/cards.json liga cada produto a uma carta do catálogo da
Liga pelo número "NNN/TTT" presente no nome ou no código do produto (imagem e ids).

Saída (somente dados que podem ir para um site público; nada de custo, clientes,
caixa, notas fiscais ou senhas):
  produtos.json / produtos.csv   catálogo com preço e estoque
  torneios.json                  torneios abertos/futuros com vagas restantes
  meta.json                      data de geração e origem
"""
import argparse
import csv
import getpass
import http.cookiejar
import json
import os
import re
import sqlite3
import sys
import unicodedata
import urllib.request
from datetime import datetime

CAMPOS_PRODUTO = ["id", "nome", "codigo", "categoria", "jogo", "preco_centavos", "preco",
                  "estoque", "disponivel", "liga_card_id", "liga_edition_id", "imagem"]


def ler_banco(caminho):
    """Lê um snapshot consistente do pdv.db sem travar o PDV (somente leitura)."""
    uri = "file:" + os.path.abspath(caminho).replace("\\", "/") + "?mode=ro"
    origem = sqlite3.connect(uri, uri=True, timeout=10)
    snap = sqlite3.connect(":memory:")
    origem.backup(snap)
    origem.close()
    snap.row_factory = sqlite3.Row
    produtos = [dict(r) for r in snap.execute(
        "SELECT * FROM produtos WHERE ativo=1 ORDER BY nome COLLATE NOCASE")]
    torneios = [dict(r) for r in snap.execute(
        "SELECT t.*,(SELECT COUNT(*) FROM inscricoes i WHERE i.torneio_id=t.id AND i.status='ativa') inscritos "
        "FROM torneios t ORDER BY data")]
    snap.close()
    return produtos, torneios


def ler_api(base, login, senha):
    """Entra na API do PDV (cookie de sessão) e lê /api/estado."""
    base = base.rstrip("/")
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                     urllib.request.ProxyHandler({}))

    def chamar(rota, corpo=None):
        req = urllib.request.Request(base + "/api/" + rota)
        if corpo is not None:
            req.data = json.dumps(corpo).encode()
            req.add_header("Content-Type", "application/json")
        try:
            with op.open(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise SystemExit(f"PDV respondeu {e.code} em /api/{rota}: {json.load(e).get('erro')}")

    if chamar("ping").get("app") != "pdv-tcg":
        raise SystemExit("O endereço não é um PDV TCG.")
    chamar("entrar", {"login": login, "senha": senha})
    estado = chamar("estado")
    try:
        chamar("sair", {})
    except SystemExit:
        pass
    return estado["produtos"], estado["torneios"]


def indice_cartas(caminho):
    idx = {}
    with open(caminho, encoding="utf-8") as f:
        for c in json.load(f):
            idx.setdefault((c["number"].lstrip("0") or "0", c["set_total"].lstrip("0") or "0"), []).append(c)
    return idx


NUM = re.compile(r"(\d{1,4}[A-Z]{0,2})\s*/\s*(\d{1,4})")


def ligar_carta(p, idx):
    for texto in (p.get("codigo") or "", p.get("nome") or ""):
        m = NUM.search(texto.upper())
        if not m:
            continue
        cands = idx.get((m.group(1).lstrip("0") or "0", m.group(2).lstrip("0") or "0"), [])
        if len(cands) > 1:  # mesmo número em coleções diferentes: desempata pelo nome
            meu = palavras(p.get("nome"))
            notas = sorted(((len(meu & (palavras(c["name_pt"]) | palavras(c["name_en"]))), c)
                            for c in cands), key=lambda x: -x[0])
            if notas[0][0] > 0 and notas[0][0] > notas[1][0]:
                return notas[0][1]
            return None
        if len(cands) == 1:
            return cands[0]
    return None


def palavras(nome):
    base = unicodedata.normalize("NFKD", (nome or "").split("(")[0].lower())
    base = "".join(ch for ch in base if not unicodedata.combining(ch))
    return set(re.findall(r"[a-z0-9]+", base))


def reais(c):
    return f"{c // 100},{c % 100:02d}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    fonte = ap.add_mutually_exclusive_group(required=True)
    fonte.add_argument("--db", help="caminho do pdv.db (ou de um backup)")
    fonte.add_argument("--api", help="endereço do PDV em execução, ex.: http://localhost:8787")
    ap.add_argument("--login", help="usuário do PDV (modo --api)")
    ap.add_argument("--out", default="site_dados", help="pasta de saída")
    ap.add_argument("--cartas", help="data/cards.json para ligar produtos às cartas da Liga")
    ap.add_argument("--com-zerados", action="store_true", help="inclui produtos sem estoque")
    a = ap.parse_args()

    if a.db:
        produtos, torneios = ler_banco(a.db)
    else:
        if not a.login:
            ap.error("--api exige --login")
        senha = os.environ.get("PDV_SENHA") or getpass.getpass("Senha do PDV: ")
        produtos, torneios = ler_api(a.api, a.login, senha)

    idx = indice_cartas(a.cartas) if a.cartas else None
    saida = []
    for p in produtos:
        est = int(p.get("estoque") or 0)
        if est <= 0 and not a.com_zerados:
            continue
        carta = ligar_carta(p, idx) if idx else None
        saida.append({
            "id": p["id"], "nome": p["nome"], "codigo": p.get("codigo"),
            "categoria": p.get("categoria"), "jogo": p.get("jogo"),
            "preco_centavos": int(p["preco"]), "preco": reais(int(p["preco"])),
            "estoque": est, "disponivel": est > 0,
            "liga_card_id": carta and carta["liga_card_id"],
            "liga_edition_id": carta and carta["liga_edition_id"],
            "imagem": carta and carta["image"],
        })

    hoje = datetime.now().strftime("%Y-%m-%d")
    abertos = []
    for t in torneios:
        if t.get("status") != "aberto" or (t.get("data") or "9999")[:10] < hoje:
            continue
        vagas = int(t.get("vagas") or 0)
        abertos.append({
            "id": t["id"], "nome": t["nome"], "jogo": t.get("jogo"), "data": t.get("data"),
            "inscricao_centavos": int(t.get("valor") or 0), "inscricao": reais(int(t.get("valor") or 0)),
            "vagas": vagas or None, "inscritos": int(t.get("inscritos") or 0),
            "vagas_restantes": (max(0, vagas - int(t.get("inscritos") or 0)) if vagas else None),
        })

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "produtos.json"), "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "produtos.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, CAMPOS_PRODUTO)
        w.writeheader()
        w.writerows(saida)
    with open(os.path.join(a.out, "torneios.json"), "w", encoding="utf-8") as f:
        json.dump(abertos, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({"gerado_em": datetime.now().isoformat(timespec="seconds"),
                   "origem": "db" if a.db else "api", "produtos": len(saida),
                   "torneios": len(abertos)}, f, ensure_ascii=False, indent=1)
    ligados = sum(1 for p in saida if p["liga_card_id"])
    print(f"{len(saida)} produtos ({ligados} ligados a cartas), {len(abertos)} torneios -> {a.out}/",
          file=sys.stderr)


if __name__ == "__main__":
    main()
