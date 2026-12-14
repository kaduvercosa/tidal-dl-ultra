import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

# Modo Atalho nos testes: sem vigia (nunca mata o processo de teste), anel
# contando só faixas e sem batida -- igual ao conftest do qobuz-dl-ultra.
os.environ["TIDAL_DL_ATALHO_LIMITE_S"] = "0"
os.environ["TIDAL_DL_ATALHO_ESCALA"] = "1"
os.environ["TIDAL_DL_ATALHO_BATIDA_S"] = "0"


def pytest_runtest_logreport(report):
    # Diagnóstico de CI: falha vira anotação do GitHub Actions (o log
    # completo nem sempre está acessível pela API).
    if report.failed:
        detalhe = str(report.longrepr)[-1500:].replace("%", "%25")
        detalhe = detalhe.replace("\r", "%0D").replace("\n", "%0A")
        os.write(2, f"\n::error title={report.nodeid}::{detalhe}\n".encode())
