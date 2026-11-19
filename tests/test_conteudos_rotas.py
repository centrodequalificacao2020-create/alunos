"""Testes da tela de Conteúdos — Opção A.

Cobre a árvore curso → matéria → módulo, filtros, criação, edição
(inclusive movimentação entre matérias), exclusão e o modal.
"""
from __future__ import annotations

import html as html_lib
import io
import json
import re

import pytest


@pytest.fixture()
def cliente(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _banco_limpo(app):
    """As rotas fazem commit; isola o banco antes e depois de cada teste."""
    from db import db

    db.session.remove()
    db.drop_all()
    db.create_all()
    yield
    db.session.remove()
    db.drop_all()
    db.create_all()


def _logar(cliente, perfil="admin"):
    with cliente.session_transaction() as sess:
        sess["usuario_id"] = 1
        sess["usuario_nome"] = f"Usuario {perfil}"
        sess["perfil"] = perfil
    return cliente


def _cenario(db_session):
    from models import Conteudo, Curso, CursoMateria, Materia, Modulo

    curso_a = Curso(nome="Curso Alfa", tipo="Técnico")
    curso_b = Curso(nome="Curso Beta", tipo="Técnico")
    curso_vazio = Curso(nome="Curso Vazio", tipo="Técnico")
    db_session.add_all([curso_a, curso_b, curso_vazio])
    db_session.flush()

    materia_a = Materia(nome="Matéria Alfa", curso_id=curso_a.id, ativa=1)
    materia_b = Materia(nome="Matéria Beta", curso_id=curso_b.id, ativa=1)
    db_session.add_all([materia_a, materia_b])
    db_session.flush()
    db_session.add_all([
        CursoMateria(curso_id=curso_a.id, materia_id=materia_a.id),
        CursoMateria(curso_id=curso_b.id, materia_id=materia_b.id),
    ])

    modulo_a1 = Modulo(materia_id=materia_a.id, nome="Módulo 1", ordem=1)
    modulo_a2 = Modulo(materia_id=materia_a.id, nome="Módulo 2", ordem=2)
    modulo_b1 = Modulo(materia_id=materia_b.id, nome="Módulo B1", ordem=1)
    db_session.add_all([modulo_a1, modulo_a2, modulo_b1])
    db_session.flush()

    aula_a1 = Conteudo(
        titulo="Aula Alfa 1",
        materia_id=materia_a.id,
        modulo="Módulo 1",
        modulo_id=modulo_a1.id,
        arquivo="https://res.cloudinary.com/demo/raw/upload/aula-a1.pdf",
    )
    aula_a2 = Conteudo(
        titulo="Aula Alfa 2",
        materia_id=materia_a.id,
        modulo="Módulo 2",
        modulo_id=modulo_a2.id,
    )
    aula_b1 = Conteudo(
        titulo="Aula Beta 1",
        materia_id=materia_b.id,
        modulo="Módulo B1",
        modulo_id=modulo_b1.id,
    )
    aula_legada = Conteudo(
        titulo="Aula Legada",
        materia_id=materia_a.id,
        modulo="Módulo Antigo",
        modulo_id=None,
    )
    db_session.add_all([aula_a1, aula_a2, aula_b1, aula_legada])
    db_session.flush()

    return {
        "curso_a": curso_a,
        "curso_b": curso_b,
        "curso_vazio": curso_vazio,
        "materia_a": materia_a,
        "materia_b": materia_b,
        "modulo_a1": modulo_a1,
        "modulo_a2": modulo_a2,
        "modulo_b1": modulo_b1,
        "aula_a1": aula_a1,
        "aula_a2": aula_a2,
        "aula_b1": aula_b1,
        "aula_legada": aula_legada,
    }


# ─── Catálogo / service ──────────────────────────────────────────────────────


class TestCatalogo:
    def test_resumo_conta_cursos_sem_conteudo(self, app, db_session):
        _cenario(db_session)
        from services import conteudos_service

        dados = conteudos_service.listar_catalogo()

        assert dados["total_aulas"] == 4
        assert dados["total_cursos"] == 2
        assert dados["total_materias"] == 2
        assert dados["total_modulos"] == 3
        assert dados["total_cursos_geral"] == 3
        assert dados["cursos_sem_conteudo"] == 1

    def test_cursos_vazios_trazem_contagem_de_materias(self, app, db_session):
        _cenario(db_session)
        from models import Curso, Materia
        from services import conteudos_service

        curso_pronto = Curso(nome="Curso Pronto", tipo="Técnico")
        db_session.add(curso_pronto)
        db_session.flush()
        db_session.add(Materia(
            nome="Matéria Pronta", curso_id=curso_pronto.id, ativa=1
        ))
        db_session.commit()

        dados = conteudos_service.listar_catalogo()
        vazios = {
            item["curso_nome"]: item for item in dados["cursos_vazios"]
        }

        assert vazios["Curso Vazio"]["total_materias"] == 0
        assert vazios["Curso Pronto"]["total_materias"] == 1
        assert dados["total_cursos_geral"] == 4

    def test_filtro_por_curso_vazio_limita_lista(self, app, db_session):
        c = _cenario(db_session)
        from services import conteudos_service

        dados = conteudos_service.listar_catalogo(
            curso_id=c["curso_vazio"].id
        )

        assert [item["curso_id"] for item in dados["cursos_vazios"]] == [
            c["curso_vazio"].id
        ]

    def test_modulo_legado_fica_por_ultimo(self, app, db_session):
        _cenario(db_session)
        from services import conteudos_service

        dados = conteudos_service.listar_catalogo()
        materia_alfa = next(
            materia
            for curso in dados["catalogo"]
            for materia in curso["materias"]
            if materia["materia_id"]
        )
        nomes = [modulo["modulo_nome"] for modulo in materia_alfa["modulos"]]
        assert nomes[-1] == "Módulo Antigo"

    def test_resolver_modulo_reutiliza_nome_normalizado(self, app, db_session):
        c = _cenario(db_session)
        from models import Modulo
        from services import conteudos_service

        modulo = conteudos_service.resolver_modulo(
            c["materia_a"].id, nome="  MÓDULO   1 "
        )
        assert modulo.id == c["modulo_a1"].id
        assert Modulo.query.filter_by(
            materia_id=c["materia_a"].id, nome="  MÓDULO   1 "
        ).count() == 0

    def test_resolver_modulo_recusa_modulo_de_outra_materia(
        self, app, db_session
    ):
        c = _cenario(db_session)
        from services import conteudos_service

        with pytest.raises(ValueError, match="não pertence"):
            conteudos_service.resolver_modulo(
                c["materia_a"].id, modulo_id=c["modulo_b1"].id
            )


# ─── Página / filtros ────────────────────────────────────────────────────────


class TestPaginaConteudos:
    def test_exige_login(self, cliente, db_session):
        resp = cliente.get("/conteudos")
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    def test_arvore_agrupa_curso_materia_modulo(self, cliente, db_session):
        _cenario(db_session)
        _logar(cliente)

        resp = cliente.get("/conteudos")

        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "📁 Curso Alfa" in html
        assert "📁 Curso Beta" in html
        assert html.index("📁 Curso Alfa") < html.index("📁 Curso Beta")
        assert "Matéria Alfa" in html
        assert "Módulo 1" in html
        assert "Aula Alfa 1" in html
        assert "Aula Beta 1" in html
        assert "Módulo Antigo" in html
        assert "legado" in html
        assert "1 curso ainda sem conteúdo" in html

    def test_filtro_por_curso_esconde_outros_cursos(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.get(f"/conteudos?curso_id={c['curso_b'].id}")
        html = resp.get_data(as_text=True)

        assert "Aula Beta 1" in html
        assert "Aula Alfa 1" not in html
        assert "📁 Curso Alfa" not in html
        assert "aula encontrada" in html

    def test_filtro_por_busca(self, cliente, db_session):
        _cenario(db_session)
        _logar(cliente)

        resp = cliente.get("/conteudos?q=Alfa+1")
        html = resp.get_data(as_text=True)

        assert "Aula Alfa 1" in html
        assert "Aula Alfa 2" not in html
        assert "Aula Beta 1" not in html

    def test_filtro_por_modulo(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.get(f"/conteudos?modulo_id={c['modulo_a2'].id}")
        html = resp.get_data(as_text=True)

        assert "Aula Alfa 2" in html
        assert "Aula Alfa 1" not in html
        assert "Aula Beta 1" not in html

    def test_conteudo_sem_materia_ou_curso_nao_quebra(self, cliente, db_session):
        from models import Conteudo, Materia

        materia_orfa = Materia(nome="Matéria Órfã", curso_id=None, ativa=1)
        db_session.add(materia_orfa)
        db_session.flush()
        db_session.add_all([
            Conteudo(titulo="Aula sem matéria", materia_id=None),
            Conteudo(titulo="Aula de matéria órfã", materia_id=materia_orfa.id),
        ])
        db_session.commit()
        _logar(cliente)

        resp = cliente.get("/conteudos")

        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Sem curso" in html
        assert "Sem matéria" in html
        assert "Matéria Órfã" in html
        assert "Aula sem matéria" in html
        assert "Aula de matéria órfã" in html

    def test_secao_cursos_sem_conteudo_oferece_acao(self, cliente, db_session):
        _cenario(db_session)
        from models import Curso, Materia

        curso_pronto = Curso(nome="Curso Pronto", tipo="Técnico")
        db_session.add(curso_pronto)
        db_session.flush()
        db_session.add(Materia(
            nome="Matéria Pronta", curso_id=curso_pronto.id, ativa=1
        ))
        db_session.commit()
        _logar(cliente)

        resp = cliente.get("/conteudos")
        html = resp.get_data(as_text=True)

        assert "Cursos sem conteúdo" in html
        assert "Curso Pronto" in html
        assert "Curso Vazio" in html
        assert f'data-curso-id="{curso_pronto.id}"' in html
        assert "＋ Adicionar conteúdo" in html
        assert "Cadastrar matéria" in html
        assert "Nenhuma matéria cadastrada" in html

    def test_filtro_por_curso_vazio_abre_a_secao(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.get(f"/conteudos?curso_id={c['curso_vazio'].id}")
        html = resp.get_data(as_text=True)

        assert "Cursos sem conteúdo" in html
        assert "Curso Vazio" in html
        assert 'aria-expanded="true"' in html
        assert 'id="cursos-vazios-body"' in html

    def test_filtro_sem_resultado_mostra_limpar(self, cliente, db_session):
        _cenario(db_session)
        _logar(cliente)

        resp = cliente.get("/conteudos?q=nao-existe")
        html = resp.get_data(as_text=True)

        assert "Nenhuma aula encontrada" in html
        assert "Limpar filtros" in html


# ─── Criação ────────────────────────────────────────────────────────────────


class TestCriarConteudo:
    def test_cria_com_modulo_existente(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.post("/conteudos", data={
            "titulo": "Nova Aula",
            "curso_id": c["curso_a"].id,
            "materia_id": c["materia_a"].id,
            "modulo_id": c["modulo_a1"].id,
            "video": "https://youtu.be/abc",
        })

        assert resp.status_code == 302
        from models import Conteudo

        novo = Conteudo.query.filter_by(titulo="Nova Aula").one()
        assert novo.materia_id == c["materia_a"].id
        assert novo.modulo_id == c["modulo_a1"].id
        assert novo.modulo == "Módulo 1"
        assert novo.video == "https://youtu.be/abc"
        assert f"curso_id={c['curso_a'].id}" in resp.headers["Location"]
        assert f"materia_id={c['materia_a'].id}" in resp.headers["Location"]

    def test_cria_com_upload_persiste_url_e_public_id(
        self, cliente, db_session, monkeypatch
    ):
        c = _cenario(db_session)
        _logar(cliente)

        monkeypatch.setattr(
            "services.storage_service.upload_arquivo",
            lambda *a, **kw: {
                "url": "https://cdn.exemplo/aula.pdf",
                "public_id": "conteudos/aula",
            },
        )

        resp = cliente.post(
            "/conteudos",
            data={
                "titulo": "Aula com PDF",
                "materia_id": c["materia_a"].id,
                "modulo_id": c["modulo_a1"].id,
                "arquivo": (io.BytesIO(b"%PDF-1.4"), "aula.pdf"),
            },
            content_type="multipart/form-data",
        )

        assert resp.status_code == 302
        from models import Conteudo

        novo = Conteudo.query.filter_by(titulo="Aula com PDF").one()
        assert novo.arquivo == "https://cdn.exemplo/aula.pdf"
        assert novo.arquivo_public_id == "conteudos/aula"

    def test_cria_modulo_novo_e_reutiliza_normalizado(
        self, cliente, db_session
    ):
        c = _cenario(db_session)
        _logar(cliente)

        for indice, nome in enumerate(
            ["Módulo 3", "modulo 3", " MÓDULO   3 "]
        ):
            resp = cliente.post("/conteudos", data={
                "titulo": f"Aula Módulo {indice}",
                "materia_id": c["materia_a"].id,
                "modulo_id": "__novo__",
                "novo_modulo": nome,
            })
            assert resp.status_code == 302

        from models import Conteudo, Modulo

        from services import conteudos_service

        modulo = Modulo.query.filter_by(
            materia_id=c["materia_a"].id, nome="Módulo 3"
        ).one()
        assert Conteudo.query.filter_by(modulo_id=modulo.id).count() == 3
        nomes = [
            item.nome
            for item in Modulo.query.filter_by(
                materia_id=c["materia_a"].id
            ).all()
        ]
        assert sum(
            1
            for nome in nomes
            if conteudos_service.chave_normalizada(nome) == "modulo 3"
        ) == 1

    def test_novo_modulo_exige_nome(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        from models import Conteudo

        antes = Conteudo.query.count()
        resp = cliente.post(
            "/conteudos",
            data={
                "titulo": "Aula sem nome de módulo",
                "materia_id": c["materia_a"].id,
                "modulo_id": "__novo__",
                "novo_modulo": "   ",
            },
            follow_redirects=True,
        )

        assert resp.status_code == 200
        assert "Informe o nome do novo módulo." in resp.get_data(as_text=True)
        assert Conteudo.query.count() == antes

    def test_titulo_obrigatorio(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        from models import Conteudo

        antes = Conteudo.query.count()
        resp = cliente.post("/conteudos", data={
            "materia_id": c["materia_a"].id,
            "modulo_id": c["modulo_a1"].id,
        }, follow_redirects=True)

        assert resp.status_code == 200
        assert "Informe o título do conteúdo." in resp.get_data(as_text=True)
        assert Conteudo.query.count() == antes

    def test_materia_obrigatoria(self, cliente, db_session):
        _cenario(db_session)
        _logar(cliente)

        from models import Conteudo

        antes = Conteudo.query.count()
        resp = cliente.post(
            "/conteudos", data={"titulo": "Sem matéria"},
            follow_redirects=True,
        )

        assert "Selecione a matéria." in resp.get_data(as_text=True)
        assert Conteudo.query.count() == antes


# ─── Edição ─────────────────────────────────────────────────────────────────


class TestEditarConteudo:
    def test_move_para_outra_materia_e_modulo(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.post(
            f"/conteudos/editar/{c['aula_a1'].id}",
            data={
                "titulo": "Aula movida",
                "materia_id": c["materia_b"].id,
                "modulo_id": c["modulo_b1"].id,
                "video": "",
            },
        )

        assert resp.status_code == 302
        from models import Conteudo

        db_session.expire_all()
        atualizado = db_session.get(Conteudo, c["aula_a1"].id)
        assert atualizado.titulo == "Aula movida"
        assert atualizado.materia_id == c["materia_b"].id
        assert atualizado.modulo_id == c["modulo_b1"].id
        assert atualizado.modulo == "Módulo B1"

    def test_falha_de_upload_mantem_arquivo_antigo(
        self, cliente, db_session, monkeypatch
    ):
        c = _cenario(db_session)
        _logar(cliente)

        aula = c["aula_a1"]
        aula.arquivo = "https://res.cloudinary.com/demo/raw/upload/antigo.pdf"
        aula.arquivo_public_id = "conteudos/antigo"
        db_session.commit()

        def _falhar(*args, **kwargs):
            raise RuntimeError("storage fora do ar")

        removidos = []
        monkeypatch.setattr(
            "services.storage_service.upload_arquivo", _falhar
        )
        monkeypatch.setattr(
            "services.storage_service.deletar_arquivo",
            lambda public_id, *a, **kw: removidos.append(public_id) or True,
        )

        resp = cliente.post(
            f"/conteudos/editar/{aula.id}",
            data={
                "titulo": "Título novo",
                "materia_id": c["materia_a"].id,
                "modulo_id": c["modulo_a1"].id,
                "arquivo": (io.BytesIO(b"%PDF-1.4 novo"), "novo.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

        assert resp.status_code == 200
        assert "Erro ao enviar arquivo" in resp.get_data(as_text=True)

        db_session.expire_all()
        atual = db_session.get(__import__("models").Conteudo, aula.id)
        assert atual.titulo == "Aula Alfa 1"
        assert atual.arquivo == (
            "https://res.cloudinary.com/demo/raw/upload/antigo.pdf"
        )
        assert atual.arquivo_public_id == "conteudos/antigo"
        assert removidos == []

    def test_upload_novo_remove_antigo_depois_do_commit(
        self, cliente, db_session, monkeypatch
    ):
        c = _cenario(db_session)
        _logar(cliente)

        aula = c["aula_a1"]
        aula.arquivo = "https://res.cloudinary.com/demo/raw/upload/antigo.pdf"
        aula.arquivo_public_id = "conteudos/antigo"
        db_session.commit()

        monkeypatch.setattr(
            "services.storage_service.upload_arquivo",
            lambda *a, **kw: {
                "url": "https://cdn.exemplo/novo.pdf",
                "public_id": "conteudos/novo",
            },
        )
        removidos = []
        monkeypatch.setattr(
            "services.storage_service.deletar_arquivo",
            lambda public_id, *a, **kw: removidos.append(public_id) or True,
        )

        resp = cliente.post(
            f"/conteudos/editar/{aula.id}",
            data={
                "titulo": "Aula com novo PDF",
                "materia_id": c["materia_a"].id,
                "modulo_id": c["modulo_a1"].id,
                "arquivo": (io.BytesIO(b"%PDF-1.4 novo"), "novo.pdf"),
            },
            content_type="multipart/form-data",
        )

        assert resp.status_code == 302
        from models import Conteudo

        db_session.expire_all()
        atual = db_session.get(Conteudo, aula.id)
        assert atual.arquivo == "https://cdn.exemplo/novo.pdf"
        assert atual.arquivo_public_id == "conteudos/novo"
        assert removidos == ["conteudos/antigo"]


# ─── Exclusão ───────────────────────────────────────────────────────────────


class TestExcluirConteudo:
    def test_exclui_progresso_liberacao_e_arquivo(
        self, cliente, db_session, monkeypatch
    ):
        c = _cenario(db_session)
        _logar(cliente)

        from models import (
            Aluno, Conteudo, Liberacao, ProgressoAula,
        )

        c["aula_a1"].arquivo_public_id = "conteudos/antigo"
        aluno = Aluno(
            nome="Aluno Teste", cpf="123.456.789-00",
            curso_id=c["curso_a"].id,
        )
        db_session.add(aluno)
        db_session.flush()
        db_session.add(ProgressoAula(
            aluno_id=aluno.id, conteudo_id=c["aula_a1"].id, concluido=1,
        ))
        db_session.add_all([
            Liberacao(
                aluno_id=aluno.id, curso_id=c["curso_a"].id,
                escopo="conteudo", referencia_id=c["aula_a1"].id,
                liberado=1,
            ),
            Liberacao(
                aluno_id=aluno.id, curso_id=c["curso_a"].id,
                escopo="conteudo", referencia_id=c["aula_a2"].id,
                liberado=1,
            ),
        ])
        db_session.commit()

        removidos = []
        monkeypatch.setattr(
            "services.storage_service.deletar_arquivo",
            lambda public_id, *a, **kw: removidos.append(public_id) or True,
        )

        resp = cliente.post(f"/conteudos/excluir/{c['aula_a1'].id}")

        assert resp.status_code == 302
        assert db_session.get(Conteudo, c["aula_a1"].id) is None
        assert ProgressoAula.query.filter_by(
            conteudo_id=c["aula_a1"].id
        ).count() == 0
        assert Liberacao.query.filter_by(
            escopo="conteudo", referencia_id=c["aula_a1"].id
        ).count() == 0
        assert Liberacao.query.filter_by(
            escopo="conteudo", referencia_id=c["aula_a2"].id
        ).count() == 1
        assert removidos == ["conteudos/antigo"]


# ─── Template / preview ─────────────────────────────────────────────────────


class TestTemplateConteudos:
    def test_titulo_com_apostrofo_gera_json_valido(self, cliente, db_session):
        c = _cenario(db_session)
        c["aula_a1"].titulo = 'Aula d\'água "especial"'
        db_session.commit()
        _logar(cliente)

        resp = cliente.get("/conteudos")
        html = resp.get_data(as_text=True)
        texto = html_lib.unescape(html)

        assert "Aula d'água" in texto
        match = re.search(r"data-conteudo='([^']*)'", html)
        assert match, "botão de edição sem data-conteudo"
        dados = json.loads(html_lib.unescape(match.group(1)))
        assert dados["titulo"] == 'Aula d\'água "especial"'

    def test_preview_admin_usa_rota_de_conteudo(self, cliente, db_session):
        c = _cenario(db_session)
        _logar(cliente)

        resp = cliente.get("/conteudos")
        html = resp.get_data(as_text=True)

        assert f"/conteudos/{c['aula_a1'].id}/arquivo" in html
        assert "/aluno/arquivo/" not in html

    def test_rota_de_arquivo_chama_proxy_para_url_remota(
        self, cliente, db_session, monkeypatch
    ):
        c = _cenario(db_session)
        _logar(cliente)

        chamadas = []

        def _proxy(url, *args, **kwargs):
            chamadas.append(url)
            from services.file_service import build_pdf_response

            return build_pdf_response(b"%PDF-1.4")

        monkeypatch.setattr("routes.conteudos.proxy_remote_file", _proxy)

        resp = cliente.get(f"/conteudos/{c['aula_a1'].id}/arquivo")

        assert resp.status_code == 200
        assert chamadas == [c["aula_a1"].arquivo]
        assert resp.headers["Content-Disposition"] == "inline"
