import os
import base64
from datetime import datetime
from io import BytesIO, StringIO
from typing import Dict, Any

import pandas as pd
import requests
from flask import Flask, render_template, request, send_file, jsonify, abort

# ------- Config -------
TZ_OFFSET = "-03:00"  # America/Sao_Paulo

MAGAZORD_TOKEN = os.getenv("MAGAZORD_TOKEN", "MZDK1bba0a0e5ba90467de50910017319b2c6dd6f6133ad9b053b788f85604ac")
MAGAZORD_SENHA = os.getenv("MAGAZORD_SENHA", "S%czHQuI0g@7")

API_URL = os.getenv("MAGAZORD_API_URL", "https://symplee.painel.magazord.com.br/api/v2/site/pedido")

def token_api() -> str:
    credenciais = f"{MAGAZORD_TOKEN}:{MAGAZORD_SENHA}"
    return base64.b64encode(credenciais.encode()).decode()

def buscar_pedidos(data_inicio_iso: str, data_fim_iso: str, limit: int = 100, order_dir: str = "desc") -> pd.DataFrame:
    headers = {"Authorization": f"Basic {token_api()}"}
    todos = []
    page = 1
    while True:
        params: Dict[str, Any] = {
            "dataHoraUltimaAlteracaoSituacao[gte]": data_inicio_iso,
            "dataHoraUltimaAlteracaoSituacao[lte]": data_fim_iso,
            "limit": limit,
            "page": page,
            "orderDirection": order_dir
        }
        resp = requests.get(API_URL, headers=headers, params=params, timeout=60)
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
    return pd.DataFrame(todos)

def br_to_iso_day_start(dt_br: str) -> str:
    d = datetime.strptime(dt_br, "%d/%m/%Y")
    return d.strftime(f"%Y-%m-%dT00:00:00{TZ_OFFSET}")

def br_to_iso_day_end(dt_br: str) -> str:
    d = datetime.strptime(dt_br, "%d/%m/%Y")
    return d.strftime(f"%Y-%m-%dT23:59:59{TZ_OFFSET}")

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
        if not data_inicio or not data_fim:
            abort(400, description="Datas são obrigatórias.")
        di_iso = br_to_iso_day_start(data_inicio)
        df_iso = br_to_iso_day_end(data_fim)
        df = buscar_pedidos(di_iso, df_iso, limit=limit, order_dir=order_dir)

        csv_text = df.to_csv(sep=";", index=False)
        csv_bytes = csv_text.encode("latin-1", errors="ignore")
        csv_buf = BytesIO(csv_bytes)
        csv_buf.seek(0)

        filename = f"pedidos_{data_inicio.replace('/','-')}_a_{data_fim.replace('/','-')}.csv"
        return send_file(csv_buf, mimetype="text/csv; charset=latin-1", as_attachment=True, download_name=filename)
    except Exception as e:
        return jsonify({"erro": str(e)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))