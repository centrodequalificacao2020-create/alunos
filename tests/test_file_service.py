"""Testes do fallback de arquivos públicos do Cloudinary (Sprint 3)."""
from __future__ import annotations

from services import file_service


class _Resposta:
    status_code = 200
    content = b"%PDF-1.4\n% teste"
    headers = {"Content-Type": "application/pdf"}

    def raise_for_status(self):
        return None


def test_cloudinary_sem_credenciais_usa_url_publica(monkeypatch):
    chamadas = []

    def _get(url, **kwargs):
        chamadas.append(url)
        return _Resposta()

    monkeypatch.setattr(
        file_service, "_configure_cloudinary_for_delivery", lambda: False
    )
    monkeypatch.setattr(file_service.requests, "get", _get)

    url = (
        "https://res.cloudinary.com/demo/raw/upload/v123/"
        "cqp/conteudos/apostila.pdf"
    )
    resposta = file_service.proxy_remote_file(url)

    assert chamadas == [url]
    assert resposta.status_code == 200
    assert resposta.mimetype == "application/pdf"
    assert resposta.headers["Content-Disposition"] == "inline"
    assert resposta.data.startswith(b"%PDF")
