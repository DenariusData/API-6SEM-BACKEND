"""
Comenta no card do Jira o resultado de cada caso de teste de integração.

O Tester escreve os casos no card (CT-01, CT-02...) e cada teste leva o ID do
caso no nome: test_ct01_..., test_ct02_... Depois do pytest, este script junta
os testes por caso e comenta no card uma tabela com ✅ ou ❌ e o link do run.
Um caso com um teste que falhou fica ❌.

Uso (job integration-tests do CI, depois do pytest com --junitxml):
    python scripts/report_test_cases_to_jira.py integration-results.xml

O card vem da branch ou do título do PR (AKA-<n>). Sem card, sem teste com
ID de caso ou sem os secrets do Jira, só avisa: nunca reprova o PR.
"""

import base64
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

CASO = re.compile(r"test_ct(\d+)_", re.IGNORECASE)
CARD = re.compile(r"AKA-\d+", re.IGNORECASE)


def card_do_pr(branch, titulo):
    """Primeiro AKA-<n> da branch; se não houver, do título do PR."""
    for texto in (branch, titulo):
        achado = CARD.search(texto or "")
        if achado:
            return achado.group(0).upper()
    return None


def casos_do_relatorio(caminho):
    """Lê o JUnit XML do pytest e devolve {"CT-01": {"teste": passou}}."""
    casos = {}
    for teste in ET.parse(caminho).getroot().iter("testcase"):
        achado = CASO.search(teste.get("name", ""))
        if not achado:
            continue
        caso = f"CT-{int(achado.group(1)):02d}"
        falhou = teste.find("failure") is not None or teste.find("error") is not None
        casos.setdefault(caso, {})[teste.get("name")] = not falhou
    return casos


def comentario(casos, link_do_run):
    """Monta o comentário em wiki markup do Jira: uma linha por caso."""
    linhas = [
        "*Resultado automático dos casos de teste de integração (CI)*",
        "",
        "||Caso||Status||Testes||",
    ]
    for caso in sorted(casos):
        testes = casos[caso]
        status = "✅ Passou" if all(testes.values()) else "❌ Falhou"
        nomes = ", ".join(
            f"{nome} {'✅' if passou else '❌'}" for nome, passou in testes.items()
        )
        linhas.append(f"|{caso}|{status}|{nomes}|")
    linhas += ["", f"[Run do CI|{link_do_run}]"]
    return "\n".join(linhas)


def comentar_no_jira(card, texto):
    base = os.environ["JIRA_BASE_URL"].rstrip("/")
    login = f"{os.environ['JIRA_EMAIL']}:{os.environ['JIRA_API_TOKEN']}"
    requisicao = urllib.request.Request(
        f"{base}/rest/api/2/issue/{card}/comment",
        data=json.dumps({"body": texto}).encode(),
        headers={
            "Authorization": "Basic " + base64.b64encode(login.encode()).decode(),
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(requisicao, timeout=30) as resposta:
        return resposta.status


def main(argv):
    card = card_do_pr(os.getenv("BRANCH"), os.getenv("PR_TITLE"))
    if not card:
        print("Sem AKA-<n> na branch nem no título: nada a comentar.")
        return 0
    if not os.path.exists(argv[1]):
        print(f"{argv[1]} não existe: os testes não rodaram.")
        return 0
    casos = casos_do_relatorio(argv[1])
    if not casos:
        print("Nenhum teste com ID de caso (test_ctNN_...): nada a comentar.")
        return 0
    texto = comentario(casos, os.getenv("RUN_URL", ""))
    print(texto)
    if not all(os.getenv(v) for v in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")):
        print("Secrets do Jira ausentes: comentário não enviado.")
        return 0
    try:
        print(f"Comentado em {card}: HTTP {comentar_no_jira(card, texto)}")
    except Exception as erro:  # o relatório nunca reprova o PR
        print(f"Não foi possível comentar em {card}: {erro}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
