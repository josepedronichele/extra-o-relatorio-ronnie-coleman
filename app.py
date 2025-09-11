import os
import base64
from datetime import datetime
from io import BytesIO
from typing import Dict, Any, List, Optional

import pandas as pd
import requests
from flask import Flask, render_template, request, send_file, jsonify, abort

# ------- Config -------
TZ_OFFSET = "-03:00"  # America/Sao_Paulo

MAGAZORD_TOKEN = os.getenv("MAGAZORD_TOKEN", "MZDK1bba0a0e5ba90467de50910017319b2c6dd6f6133ad9b053b788f85604ac")
MAGAZORD_SENHA = os.getenv("MAGAZORD_SENHA", "S%czHQuI0g@7")

API_URL_PEDIDO = os.getenv("MAGAZORD_API_URL", "https://symplee.painel.magazord.com.br/api/v2/site/pedido")
BASE_URL = os.getenv("MAGAZORD_BASE_URL", "https://symplee.painel.magazord.com.br")

def token_api() -> str:
    credenciais = f"{MAGAZORD_TOKEN}:{MAGAZORD_SENHA}"
    return base64.b64encode(credenciais.encode()).decode()

def buscar_pedidos(data_inicio_iso: str, data_fim_iso: str, limit: int = 100, order_dir: str = "desc") -> pd.DataFrame:
    headers = {"Authorization": f"Basic {token_api()}"}
    todos: List[Dict[str, Any]] = []
    page = 1
    while True:
        params: Dict[str, Any] = {
            "dataHoraUltimaAlteracaoSituacao[gte]": data_inicio_iso,
            "dataHoraUltimaAlteracaoSituacao[lte]": data_fim_iso,
            "limit": limit,
            "page": page,
            "orderDirection": order_dir
        }
        resp = requests.get(API_URL_PEDIDO, headers=headers, params=params, timeout=60)
        if resp.status_code != 200:
            raise RuntimeError(f"Erro {resp.status_code}: {resp.text}")
        dados = resp.json().get("data", {})
        items = dados.get("items", [])
        if not items:
            break
        todos.extend(items)
        if not dados.get("has_more"):
            break
        page += 1
    df = pd.DataFrame(todos)
    return df

def br_to_iso_day_start(dt_br: str) -> str:
    d = datetime.strptime(dt_br, "%d/%m/%Y")
    return d.strftime(f"%Y-%m-%dT00:00:00{TZ_OFFSET}")

def br_to_iso_day_end(dt_br: str) -> str:
    d = datetime.strptime(dt_br, "%d/%m/%Y")
    return d.strftime(f"%Y-%m-%dT23:59:59{TZ_OFFSET}")

# -------- Pessoa helpers ----------
def get_pessoa(pessoa_id: str, base_url: str = BASE_URL) -> Optional[Dict[str, Any]]:
    """Chama /api/v2/site/pessoa/{id} e retorna dict com campos úteis."""
    if not pessoa_id:
        return None
    url = f"{base_url}/api/v2/site/pessoa/{pessoa_id}"
    params = {"listaEnderecos": 1}
    headers = {"Authorization": f"Basic {token_api()}"}
    resp = requests.get(url, headers=headers, params=params, timeout=60)
    if resp.status_code != 200:
        return None
    data = resp.json().get("data", {})
    pessoa_info = {
        "id": data.get("id"),
        "nome": data.get("nome"),
        "cpf": data.get("cpfCnpj"),
        "dataNascimento": data.get("dataNascimento"),
        "email": data.get("email"),
    }
    enderecos = data.get("pessoaEndereco", [])
    if enderecos:
        end = enderecos[0]
        pessoa_info.update({
            "logradouro": end.get("logradouro"),
            "numero": end.get("numero"),
            "bairro": end.get("bairro"),
            "cep": end.get("cep"),
            "cidade": end.get("cidadeNome"),
            "estado": end.get("estadoSigla"),
            "complemento": end.get("complemento"),
        })
    return pessoa_info

def normalize_pessoa_id(val) -> Optional[str]:
    if pd.isna(val):
        return None
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if not s:
        return None
    # zero-fill comum do seu script, 5 dígitos
    try:
        n = int(s)
        return f"{n:05d}"
    except Exception:
        return s

def enrich_with_birthdate(df: pd.DataFrame) -> pd.DataFrame:
    """Adiciona coluna dataNascimento consultando a API de pessoa quando possível.
       Procura a coluna de id de pessoa em várias alternativas.
    """
    if df.empty:
        df["dataNascimento"] = []
        return df

    candidates = ["pessoa", "pessoaId", "idPessoa", "clienteId", "cliente", "pessoal", "id_cliente"]
    id_col = next((c for c in candidates if c in df.columns), None)
    if id_col is None:
        # cria coluna vazia para não quebrar o fluxo
        df["dataNascimento"] = None
        return df

    ids = df[id_col].map(normalize_pessoa_id)
    unique_ids = sorted(set(i for i in ids.dropna().unique() if i))

    cache: Dict[str, Dict[str, Any]] = {}
    for pid in unique_ids:
        info = get_pessoa(pid)
        if info:
            cache[pid] = info

    # mapeia para a coluna nova
    df["dataNascimento"] = ids.map(lambda x: cache.get(x, {}).get("dataNascimento") if x else None)
    # (opcional) pode devolver também e-mail/cpf, só descomentar:
    # df["cpf_pessoa"] = ids.map(lambda x: cache.get(x, {}).get("cpf") if x else None)
    # df["email_pessoa"] = ids.map(lambda x: cache.get(x, {}).get("email") if x else None)
    return df

# -------- App ---------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, template_folder=os.path.join(BASE_DIR, "templates"), static_folder=os.path.join(BASE_DIR, "static"))

@app.get("/")
def index():
    return render_template("index.html")

@app.post("/exportar")
def exportar():
    try:
        data_inicio = request.form.get("data_inicio")
        data_fim = request.form.get("data_fim")
        limit = int(request.form.get("limit", "100"))
        order_dir = request.form.get("orderDirection", "desc")
        incluir_nascimento = request.form.get("incluirNascimento") == "on"

        if not data_inicio or not data_fim:
            abort(400, description="Datas são obrigatórias.")

        di_iso = br_to_iso_day_start(data_inicio)
        df_iso = br_to_iso_day_end(data_fim)

        df = buscar_pedidos(di_iso, df_iso, limit=limit, order_dir=order_dir)

        if incluir_nascimento:
            df = enrich_with_birthdate(df)

        # Para estabilidade, garantimos latin-1 convertendo texto->bytes
        csv_text = df.to_csv(sep=";", index=False)
        csv_bytes = csv_text.encode("latin-1", errors="ignore")
        csv_buf = BytesIO(csv_bytes)
        csv_buf.seek(0)

        filename = f"pedidos_{data_inicio.replace('/','-')}_a_{data_fim.replace('/','-')}.csv"
        if incluir_nascimento:
            filename = filename.replace(".csv", "_com_nascimento.csv")

        return send_file(csv_buf, mimetype="text/csv; charset=latin-1", as_attachment=True, download_name=filename)
    except Exception as e:
        return jsonify({"erro": str(e)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
