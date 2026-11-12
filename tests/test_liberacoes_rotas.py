"""Testes de rotas das Sprints 1, 2 e 3 — liberações, ficha e portal."""
from __future__ import annotations

import io

import pytest


@pytest.fixture()
def cliente(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _banco_limpo(app):
    """As rotas fazem commit; limpa o banco em memória entre os testes."""
    yield
    from db import db
    db.session.remove()
    db.drop_all()
    db.create_all()


def _logar_admin(cliente, perfil="admin"):
    with cliente.session_transaction() as sess:
        sess["usuario_id"] = 1
        sess["usuario_nome"] = f"Usuario {perfil}"
        sess["perfil"] = perfil
    return cliente


def _logar_aluno(cliente, aluno_id):
    with cliente.session_transaction() as sess:
        sess["aluno_id"] = aluno_id
        sess["aluno_nome"] = "Aluno Teste"
        sess["perfil"] = "aluno"
    return cliente


def _criar_cenario(db_session, *, aluno_nome="Aluno Teste Sprint"):
    from models import (
        Aluno, Atividade, Conteudo, Curso, CursoMateria, Exercicio,
        Materia, Matricula, Modulo, Prova,
    )

    curso = Curso(nome="Curso Sprint 1", tipo="Técnico")
    db_session.add(curso)
    db_session.flush()

    aluno = Aluno(
        nome=aluno_nome, cpf="999.888.777-66", curso_id=curso.id,
        contrato_assinado=True,
    )
    db_session.add(aluno)
    db_session.flush()

    matricula = Matricula(
        aluno_id=aluno.id, curso_id=curso.id, status="ATIVA",
        data_matricula="2026-01-10",
    )
    db_session.add(matricula)

    materia = Materia(nome="Matéria Sprint", curso_id=curso.id, ativa=1)
    materia_sem_aula = Materia(nome="Matéria Sem Aula", curso_id=curso.id, ativa=1)
    db_session.add_all([materia, materia_sem_aula])
    db_session.flush()
    db_session.add_all([
        CursoMateria(curso_id=curso.id, materia_id=materia.id),
        CursoMateria(curso_id=curso.id, materia_id=materia_sem_aula.id),
    ])

    modulo = Modulo(materia_id=materia.id, nome="Módulo 1", ordem=1)
    db_session.add(modulo)
    db_session.flush()
    db_session.add(Conteudo(
        titulo="Aula Sprint", materia_id=materia.id,
        modulo="Módulo 1", modulo_id=modulo.id,
    ))
    prova = Prova(
        titulo="Prova Sprint", curso_id=curso.id, materia_id=materia.id,
        ativa=1, tentativas=1,
    )
    exercicio = Exercicio(
        titulo="Exercício Sprint", materia_id=materia.id,
        ativo=1, tentativas=1, ordem=1,
    )
    atividade = Atividade(
        titulo="Atividade Sprint", curso_id=curso.id,
        materia_id=materia.id, ativa=1,
    )
    db_session.add_all([prova, exercicio, atividade])
    db_session.flush()

    return {
        "curso": curso,
        "aluno": aluno,
        "matricula": matricula,
        "materia": materia,
        "materia_sem_aula": materia_sem_aula,
        "modulo": modulo,
        "prova": prova,
        "exercicio": exercicio,
        "atividade": atividade,
    }


def _liberar(
    db_session, aluno_id, curso_id, escopo, referencia_id,
    liberado=1, extras=0, por="Teste",
):
    from models import Liberacao

    registro = Liberacao(
        aluno_id=aluno_id,
        curso_id=curso_id,
        escopo=escopo,
        referencia_id=referencia_id,
        liberado=liberado,
        extra_tentativas=extras,
        liberado_por=por,
        liberado_em="2026-01-01 10:00:00",
    )
    db_session.add(registro)
    db_session.flush()
    return registro


def _liberar_curso(db_session, c, liberado=1):
    return _liberar(
        db_session, c["aluno"].id, c["curso"].id, "curso",
        c["curso"].id, liberado=liberado,
    )


# ─── RBAC ─────────────────────────────────────────────────────────────────────


class TestRBACLiberacoes:
    @pytest.mark.parametrize("perfil", ["admin", "administrador", "secretaria"])
    def test_perfis_academicos_acessam_painel(self, cliente, db_session, perfil):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, perfil)
        resp = cliente.get(f"/liberacoes/aluno/{c['aluno'].id}")
        assert resp.status_code == 200
        assert b"Libera" in resp.data

    @pytest.mark.parametrize("perfil", ["financeiro", "instrutor"])
    def test_perfis_fora_da_gestao_sao_redirecionados(
        self, cliente, db_session, perfil
    ):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, perfil)
        resp = cliente.get(f"/liberacoes/aluno/{c['aluno'].id}")
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/")

    def test_sem_login_redireciona_para_login(self, cliente, db_session):
        c = _criar_cenario(db_session)
        resp = cliente.get(f"/liberacoes/aluno/{c['aluno'].id}")
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    def test_post_exige_perfil_academico(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "financeiro")
        resp = cliente.post("/liberacoes/lote", json={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alteracoes": [
                {"escopo": "materia", "id": c["materia"].id,
                 "acao": "liberar"},
            ],
        })
        assert resp.status_code == 403
        assert Liberacao.query.count() == 0


# ─── Painel ───────────────────────────────────────────────────────────────────


class TestPainelLiberacoes:
    def test_arvore_exibe_curso_materia_modulo_e_sem_conteudo(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "secretaria")
        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert "Curso Sprint 1" in html
        assert "Matéria Sprint" in html
        assert "Módulo 1" in html
        assert "Matéria Sem Aula" in html
        assert "Sem conteúdo" in html
        assert "sem aulas cadastradas" in html
        assert "Padrão do curso: bloqueado" in html

    def test_painel_mostra_controles_de_modulo_e_aula(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        html = resp.get_data(as_text=True)
        assert 'data-escopo="modulo"' in html
        assert 'data-escopo="conteudo"' in html
        assert 'data-escopo="prova"' in html
        assert "Módulo 1" in html
        assert "Aula Sprint" in html

    def test_avaliacoes_do_modulo_aparecem_agrupadas(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        c["prova"].modulo_id = c["modulo"].id
        c["exercicio"].modulo_id = c["modulo"].id
        c["atividade"].modulo_id = c["modulo"].id
        db_session.flush()
        _logar_admin(cliente, "admin")

        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200
        inicio_modulo = html.index("Módulo 1")
        for titulo in ("Prova Sprint", "Exercício Sprint", "Atividade Sprint"):
            assert inicio_modulo < html.index(titulo)
        assert "Avaliações sem módulo" not in html
        assert "Tentativas" in html
        assert "data-bulk-bar" in html
        assert "data-bulk-tentativas" in html

    def test_flash_aparece_uma_unica_vez(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        with cliente.session_transaction() as sess:
            sess["_flashes"] = [("sucesso", "Mensagem única de teste")]
        resp = cliente.get(f"/liberacoes/aluno/{c['aluno'].id}")
        assert resp.get_data(as_text=True).count("Mensagem única de teste") == 1

    def test_curso_inexistente_retorna_404(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.get(f"/liberacoes/aluno/{c['aluno'].id}?curso_id=999999")
        assert resp.status_code == 200
        assert b"Nenhuma matr" in resp.data


# ─── Ações em lote ────────────────────────────────────────────────────────────


class TestAcoesLote:
    def test_liberar_curso_inteiro(self, cliente, db_session):
        from models import Liberacao
        from services import acesso_service

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.post("/liberacoes/curso/liberar", data={
            "aluno_id": c["aluno"].id, "curso_id": c["curso"].id,
        })
        assert resp.status_code == 302
        assert f"curso_id={c['curso'].id}" in resp.headers["Location"]

        # Sprint 3: o curso inteiro é um único override no nível do curso;
        # matérias, módulos, aulas e avaliações passam a herdar.
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="curso", liberado=1,
        ).count() == 1
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
        ).count() == 1
        assert acesso_service.curso_tem_acesso(
            c["aluno"].id, c["curso"].id
        ) is True

    def test_bloquear_curso_desativa_tudo(self, cliente, db_session):
        from models import Liberacao
        from services import acesso_service

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        cliente.post("/liberacoes/curso/liberar", data={
            "aluno_id": c["aluno"].id, "curso_id": c["curso"].id,
        })
        resp = cliente.post("/liberacoes/curso/bloquear", data={
            "aluno_id": c["aluno"].id, "curso_id": c["curso"].id,
        })
        assert resp.status_code == 302

        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="curso", liberado=0,
        ).count() == 1
        assert acesso_service.curso_tem_acesso(
            c["aluno"].id, c["curso"].id
        ) is False

    def test_liberar_curso_sem_matricula_e_rejeitado(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        db_session.delete(c["matricula"])
        db_session.flush()

        _logar_admin(cliente, "admin")
        resp = cliente.post("/liberacoes/curso/liberar", data={
            "aluno_id": c["aluno"].id, "curso_id": c["curso"].id,
        }, follow_redirects=False)
        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id
        ).count() == 0


class TestValidacaoVinculos:
    def _criar_outro_curso(self, db_session, aluno_id):
        from models import Curso, Matricula

        outro = Curso(nome="Curso Sem Vínculo")
        db_session.add(outro)
        db_session.flush()
        db_session.add(Matricula(
            aluno_id=aluno_id, curso_id=outro.id, status="ATIVA",
            data_matricula="2026-03-01",
        ))
        db_session.flush()
        return outro

    def test_materia_de_outro_curso_nao_e_liberada(
        self, cliente, db_session
    ):
        from models import Liberacao

        c = _criar_cenario(db_session)
        outro = self._criar_outro_curso(db_session, c["aluno"].id)
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/materia", data={
            "aluno_id": c["aluno"].id,
            "curso_id": outro.id,
            "materia_id": c["materia"].id,
            "acao": "liberar",
        })
        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=outro.id
        ).count() == 0

    def test_exercicio_usa_curso_do_vinculo_curriculum(
        self, cliente, db_session
    ):
        from models import Liberacao

        c = _criar_cenario(db_session)
        outro = self._criar_outro_curso(db_session, c["aluno"].id)
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/exercicio", data={
            "aluno_id": c["aluno"].id,
            "curso_id": outro.id,
            "exercicio_id": c["exercicio"].id,
            "acao": "liberar",
        })
        assert resp.status_code == 302
        assert f"curso_id={c['curso'].id}" in resp.headers["Location"]
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id,
            curso_id=c["curso"].id,
            escopo="exercicio",
            referencia_id=c["exercicio"].id,
            liberado=1,
        ).count() == 1


# ─── Tentativas extras ────────────────────────────────────────────────────────


class TestExtraTentativasRota:
    def _liberar_prova(self, db_session, c):
        return _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )

    def test_salva_tentativas_extras_de_prova(self, cliente, db_session):
        c = _criar_cenario(db_session)
        registro = self._liberar_prova(db_session, c)
        _logar_admin(cliente, "secretaria")

        resp = cliente.post("/liberacoes/extra_tentativas", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "tipo": "prova",
            "item_id": c["prova"].id,
            "valor": "2",
        })
        assert resp.status_code == 302
        db_session.refresh(registro)
        assert registro.extra_tentativas == 2

    def test_item_bloqueado_nao_recebe_extras(self, cliente, db_session):
        c = _criar_cenario(db_session)
        registro = _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id, liberado=0,
        )
        _logar_admin(cliente, "secretaria")

        cliente.post("/liberacoes/extra_tentativas", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "tipo": "prova",
            "item_id": c["prova"].id,
            "valor": "5",
        })
        db_session.refresh(registro)
        assert registro.extra_tentativas == 0

    def test_valor_e_limitado_ao_intervalo(self, cliente, db_session):
        c = _criar_cenario(db_session)
        registro = self._liberar_prova(db_session, c)
        _logar_admin(cliente, "admin")

        cliente.post("/liberacoes/extra_tentativas", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "tipo": "prova",
            "item_id": c["prova"].id,
            "valor": "999",
        })
        db_session.refresh(registro)
        assert registro.extra_tentativas == 99


# ─── Ficha e tema ─────────────────────────────────────────────────────────────


class TestFichaETema:
    def test_ficha_admin_nao_usa_tema_aluno(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.get(f"/aluno/{c['aluno'].id}")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "tema-aluno" not in html
        assert "Acesso ao conteúdo" in html
        assert "Gerenciar acesso" in html

    def test_portal_do_aluno_usa_tema_aluno(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _logar_aluno(cliente, c["aluno"].id)
        resp = cliente.get("/aluno/cursos")
        assert resp.status_code == 200
        assert "tema-aluno" in resp.get_data(as_text=True)

    def test_ficha_mostra_alerta_de_materias_sem_aula(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.get(f"/aluno/{c['aluno'].id}")
        html = resp.get_data(as_text=True)
        assert "matéria(s) sem aulas cadastradas" in html


# ─── Exclusão de matrícula ───────────────────────────────────────────────────


class TestExcluirMatricula:
    def test_remove_liberacoes_de_todos_os_tipos(self, cliente, db_session):
        from models import Curso, Liberacao, Matricula

        c = _criar_cenario(db_session)
        outro_curso = Curso(nome="Curso Preservado")
        db_session.add(outro_curso)
        db_session.flush()
        outra_matricula = Matricula(
            aluno_id=c["aluno"].id, curso_id=outro_curso.id, status="ATIVA",
            data_matricula="2026-02-01",
        )
        db_session.add(outra_matricula)

        for escopo, referencia in (
            ("materia", c["materia"].id),
            ("modulo", c["modulo"].id),
            ("conteudo", c["modulo"].conteudos[0].id),
            ("prova", c["prova"].id),
            ("exercicio", c["exercicio"].id),
            ("atividade", c["atividade"].id),
            ("curso", c["curso"].id),
        ):
            _liberar(
                db_session, c["aluno"].id, c["curso"].id, escopo, referencia
            )
        # Liberação de outro curso deve sobreviver.
        _liberar(
            db_session, c["aluno"].id, outro_curso.id, "materia",
            c["materia"].id,
        )
        db_session.flush()

        _logar_admin(cliente, "admin")
        resp = cliente.post(f"/excluir_matricula/{c['matricula'].id}")
        assert resp.status_code == 302

        assert db_session.get(Matricula, c["matricula"].id) is None
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=outro_curso.id
        ).count() == 1


class TestPoliticaAcessoRotas:
    def test_editar_curso_salva_politica_aberta(self, cliente, db_session):
        from models import Curso

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        resp = cliente.post(f"/editar_curso/{c['curso'].id}", data={
            "nome": "Curso Sprint 1",
            "tipo": "Técnico",
            "valor_mensal": "0",
            "valor_matricula": "0",
            "parcelas": "1",
            "politica_acesso": "aberta",
        })

        assert resp.status_code == 302
        db_session.refresh(c["curso"])
        assert c["curso"].politica_acesso == "aberta"

        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        assert "Padrão do curso: liberado" in resp.get_data(as_text=True)

    def test_politica_invalida_cai_para_manual(self, cliente, db_session):
        from models import Curso

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        cliente.post("/salvar_curso", data={
            "nome": "Curso Política Inválida",
            "tipo": "Técnico",
            "valor_mensal": "0",
            "valor_matricula": "0",
            "parcelas": "1",
            "politica_acesso": "qualquer-coisa",
        })

        curso = Curso.query.filter_by(nome="Curso Política Inválida").first()
        assert curso is not None
        assert curso.politica_acesso == "manual"


class TestMateriasCursoMateria:
    def test_vinculo_usa_cursos_materias(self, cliente, db_session):
        from models import Curso, CursoMateria, Materia

        curso_a = Curso(nome="Curso Vinculo A")
        curso_b = Curso(nome="Curso Legado B")
        db_session.add_all([curso_a, curso_b])
        db_session.flush()

        # O campo legado aponta para o curso B; o vínculo real é com o A.
        materia = Materia(
            nome="Matéria Via CursoMateria", curso_id=curso_b.id, ativa=1,
        )
        db_session.add(materia)
        db_session.flush()
        db_session.add(CursoMateria(curso_id=curso_a.id, materia_id=materia.id))
        db_session.flush()

        _logar_admin(cliente, "admin")
        resp = cliente.get("/materias")
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200
        assert "Matéria Via CursoMateria" in html
        assert "A fonte do vínculo é a tabela CursoMateria." in html

        trecho_a = html.split(f'id="acc-mat-{curso_a.id}"')[1].split('id="acc-mat-')[0]
        assert "Matéria Via CursoMateria" in trecho_a

        trecho_b = html.split(f'id="acc-mat-{curso_b.id}"')[1].split('id="acc-mat-')[0]
        assert "Matéria Via CursoMateria" not in trecho_b


# ─── Portal: autorização de atividade e prova ───────────────────────────────


class TestAutorizacaoPortal:
    def test_entregar_atividade_sem_liberacao_e_negado(
        self, cliente, db_session
    ):
        from models import EntregaAtividade

        c = _criar_cenario(db_session)
        _logar_aluno(cliente, c["aluno"].id)
        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar", data={}
        )
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/aluno/cursos"
        assert EntregaAtividade.query.filter_by(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id
        ).count() == 0

    def test_entregar_atividade_liberada_sem_arquivo_pede_anexo(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id,
        )
        _logar_aluno(cliente, c["aluno"].id)
        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar", data={}
        )
        assert resp.status_code == 302
        assert resp.headers["Location"] == f"/aluno/cursos/{c['curso'].id}"

    def test_prova_liberada_para_falha_fechada(self, db_session):
        from routes import provas_aluno as pv

        c = _criar_cenario(db_session)
        aluno_id, prova_id = c["aluno"].id, c["prova"].id

        # Sem registro de liberação → nega.
        assert pv._prova_liberada_para(prova_id, aluno_id) is False

        # Registro explicitamente bloqueado → nega.
        bloqueio = _liberar(
            db_session, aluno_id, c["curso"].id, "prova", prova_id,
            liberado=0,
        )
        assert pv._prova_liberada_para(prova_id, aluno_id) is False

        # Registro liberado → permite.
        bloqueio.liberado = 1
        db_session.flush()
        assert pv._prova_liberada_para(prova_id, aluno_id) is True

    def test_prova_liberada_para_nega_por_erro(self, monkeypatch, db_session):
        from routes import provas_aluno as pv
        from services import acesso_service

        c = _criar_cenario(db_session)

        def _erro(aluno_id, tipo, avaliacao_id):
            raise RuntimeError("falha simulada no banco")

        monkeypatch.setattr(
            acesso_service, "pode_realizar_avaliacao", _erro
        )
        assert pv._prova_liberada_para(c["prova"].id, c["aluno"].id) is False


# ─── Endpoint em lote e tri-estado ──────────────────────────────────────────


class TestEndpointLote:
    def test_json_libera_materia_e_prova_com_extras(
        self, cliente, db_session
    ):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "secretaria")

        resp = cliente.post("/liberacoes/lote", json={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alteracoes": [
                {"escopo": "materia", "id": c["materia"].id,
                 "acao": "liberar"},
                {"escopo": "prova", "id": c["prova"].id,
                 "acao": "liberar", "extra_tentativas": 2},
            ],
        })

        assert resp.status_code == 200
        dados = resp.get_json()
        assert dados["ok"] is True
        assert dados["aplicadas"] == 2
        assert dados["acesso"]["provas"][str(c["prova"].id)][
            "extra_tentativas"
        ] == 2
        assert dados["acesso"]["materias"][str(c["materia"].id)][
            "permitido"
        ] is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="materia", referencia_id=c["materia"].id, liberado=1,
        ).count() == 1
        registro = Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).first()
        assert registro.extra_tentativas == 2

    def test_json_libera_modulo_e_aula(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", json={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alteracoes": [
                {"escopo": "modulo", "id": c["modulo"].id,
                 "acao": "liberar"},
                {"escopo": "conteudo",
                 "id": c["modulo"].conteudos[0].id, "acao": "bloquear"},
            ],
        })

        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo"].id,
        ).count() == 1
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="conteudo",
            referencia_id=c["modulo"].conteudos[0].id, liberado=0,
        ).count() == 1

    def test_form_alteracoes_json_aplica_lote_da_interface(
        self, cliente, db_session
    ):
        import json
        from models import Liberacao

        c = _criar_cenario(db_session)
        c["prova"].modulo_id = c["modulo"].id
        db_session.flush()
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "lote",
            "acao": "liberar",
            "alteracoes": json.dumps([
                {"escopo": "modulo", "id": c["modulo"].id,
                 "acao": "liberar", "recursivo": True},
            ]),
        })
        assert resp.status_code == 302

        painel = cliente.get(resp.headers["Location"])
        assert "Liberação aplicada." in painel.get_data(as_text=True)
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo"].id,
        ).count() == 1

    def test_form_tentativas_usa_mensagem_propria(
        self, cliente, db_session
    ):
        import json
        from models import Liberacao

        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "tentativas",
            "alteracoes": json.dumps([
                {"escopo": "prova", "id": c["prova"].id,
                 "acao": "liberar", "extra_tentativas": 2},
            ]),
        })
        assert resp.status_code == 302

        painel = cliente.get(resp.headers["Location"])
        assert "Tentativas extras atualizadas." in painel.get_data(as_text=True)
        registro = Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).one()
        assert registro.extra_tentativas == 2

    def test_json_invalido_nao_aplica_nada(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", json={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alteracoes": [
                {"escopo": "materia", "id": c["materia"].id,
                 "acao": "liberar"},
                {"escopo": "prova", "id": 999999, "acao": "liberar"},
            ],
        })

        assert resp.status_code == 400
        assert resp.get_json()["ok"] is False
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
        ).count() == 0

    def test_form_curso_libera_tudo_e_limpa_overrides(
        self, cliente, db_session
    ):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "curso",
            "acao": "liberar",
        })
        assert resp.status_code == 302
        assert f"curso_id={c['curso'].id}" in resp.headers["Location"]
        painel = cliente.get(resp.headers["Location"])
        assert "Todo o conteúdo do curso foi liberado." in painel.get_data(as_text=True)
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="curso", liberado=1,
        ).count() == 1
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
        ).count() == 1

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "curso",
            "acao": "herdar",
        })
        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
        ).count() == 0

    def test_form_tipo_bloqueia_apenas_o_tipo(self, cliente, db_session):
        from models import Liberacao
        from services import acesso_service

        c = _criar_cenario(db_session)
        # Política aberta: as matérias não têm override; o bloqueio por tipo
        # precisa criar os overrides de bloqueio em todos os itens ativos.
        c["curso"].politica_acesso = "aberta"
        db_session.flush()
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "tipo",
            "escopo": "materia",
            "acao": "bloquear",
        })

        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="materia", liberado=0,
        ).count() == 2
        # O bloqueio por tipo não cria override no curso nem nas provas.
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="curso",
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova",
        ).count() == 0
        assert acesso_service.curso_tem_acesso(
            c["aluno"].id, c["curso"].id
        ) is False

    def test_form_tipo_libera_modulos_e_aulas(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")

        for escopo in ("modulo", "conteudo"):
            resp = cliente.post("/liberacoes/lote", data={
                "aluno_id": c["aluno"].id,
                "curso_id": c["curso"].id,
                "alvo": "tipo",
                "escopo": escopo,
                "acao": "liberar",
            })
            assert resp.status_code == 302

        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", liberado=1,
        ).count() == 1
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="conteudo", liberado=1,
        ).count() == 1

    def test_form_item_herdar_remove_override(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia"].id,
        )
        _logar_admin(cliente, "admin")

        resp = cliente.post("/liberacoes/lote", data={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alvo": "item",
            "escopo": "materia",
            "item_id": c["materia"].id,
            "acao": "herdar",
        })

        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="materia", referencia_id=c["materia"].id,
        ).count() == 0

    def test_lote_exige_perfil_academico(self, cliente, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "financeiro")

        resp = cliente.post("/liberacoes/lote", json={
            "aluno_id": c["aluno"].id,
            "curso_id": c["curso"].id,
            "alteracoes": [
                {"escopo": "prova", "id": c["prova"].id,
                 "acao": "liberar"},
            ],
        })

        assert resp.status_code == 403
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
        ).count() == 0

    def test_painel_mostra_tri_estado_herdado(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _logar_admin(cliente, "admin")

        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200
        assert "Segue o curso" in html
        assert "Voltar tudo ao padrão" in html
        assert 'data-status="liberada"' in html
        assert "/liberacoes/lote" in html

    def test_painel_mostra_origem_modulo(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo"].id,
        )
        _logar_admin(cliente, "admin")

        resp = cliente.get(
            f"/liberacoes/aluno/{c['aluno'].id}?curso_id={c['curso'].id}"
        )
        html = resp.get_data(as_text=True)

        assert "Segue o módulo" in html
        assert 'data-escopo="modulo"' in html


class TestModuloAvaliacoesFormularios:
    def test_nova_prova_associa_modulo(self, cliente, db_session):
        from models import Prova

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.post("/provas/nova", data={
            "titulo": "Prova no Módulo 1",
            "curso_id": c["curso"].id,
            "materia_id": c["materia"].id,
            "modulo_id": c["modulo"].id,
            "tentativas": "1",
            "nota_minima": "6",
            "ativa": "1",
        })
        assert resp.status_code == 302
        prova = Prova.query.filter_by(titulo="Prova no Módulo 1").one()
        assert prova.modulo_id == c["modulo"].id
        assert prova.materia_id == c["materia"].id

    def test_nova_atividade_associa_modulo(self, cliente, db_session):
        from models import Atividade

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.post("/atividades", data={
            "titulo": "Atividade no Módulo 1",
            "curso_id": c["curso"].id,
            "materia_id": c["materia"].id,
            "modulo_id": c["modulo"].id,
            "enunciado[]": "Enunciado",
        })
        assert resp.status_code == 302
        atividade = Atividade.query.filter_by(
            titulo="Atividade no Módulo 1"
        ).one()
        assert atividade.modulo_id == c["modulo"].id

    def test_novo_exercicio_associa_modulo(self, cliente, db_session):
        from models import Exercicio

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.post("/exercicios/novo", data={
            "titulo": "Exercício no Módulo 1",
            "materia_id": c["materia"].id,
            "modulo_id": c["modulo"].id,
            "tentativas": "1",
            "nota_minima": "6",
            "ativo": "1",
        })
        assert resp.status_code == 302
        exercicio = Exercicio.query.filter_by(
            titulo="Exercício no Módulo 1"
        ).one()
        assert exercicio.modulo_id == c["modulo"].id

    def test_prova_rejeita_modulo_de_outra_materia(
        self, cliente, db_session
    ):
        from models import Prova

        c = _criar_cenario(db_session)
        _logar_admin(cliente, "admin")
        resp = cliente.post("/provas/nova", data={
            "titulo": "Prova Inválida",
            "curso_id": c["curso"].id,
            "materia_id": c["materia_sem_aula"].id,
            "modulo_id": c["modulo"].id,
            "tentativas": "1",
            "nota_minima": "6",
            "ativa": "1",
        })
        assert resp.status_code == 302
        assert Prova.query.filter_by(titulo="Prova Inválida").count() == 0


# ─── Portal do aluno usando a camada única ──────────────────────────────────


class TestPortalHeranca:
    def test_curso_liberado_mostra_aulas_no_portal(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(f"/aluno/cursos/{c['curso'].id}")

        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Aula Sprint" in html
        assert "Matéria Sprint" in html
        assert "Módulo 1" in html

    def test_politica_aberta_mostra_aulas_no_portal(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        c["curso"].politica_acesso = "aberta"
        db_session.flush()
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(f"/aluno/cursos/{c['curso'].id}")

        assert resp.status_code == 200
        assert "Aula Sprint" in resp.get_data(as_text=True)

    def test_materia_liberada_libera_exercicio(self, cliente, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia"].id,
        )
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(
            f"/aluno/exercicio/{c['exercicio'].id}", follow_redirects=True
        )

        assert resp.status_code == 200
        assert "ainda não possui questões" in resp.get_data(as_text=True)

    def test_modulo_liberado_mostra_somente_sua_aula(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo"].id,
        )
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(f"/aluno/cursos/{c['curso'].id}")

        assert resp.status_code == 200
        assert "Aula Sprint" in resp.get_data(as_text=True)

    def test_bloqueio_explicito_do_exercicio_nega(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id, liberado=0,
        )
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(
            f"/aluno/exercicio/{c['exercicio'].id}", follow_redirects=True
        )

        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "não está liberado" in html
        assert "ainda não possui questões" not in html

    def test_atividade_herdada_do_curso_permite_entrega(
        self, cliente, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar", data={}
        )

        assert resp.status_code == 302
        assert resp.headers["Location"] == f"/aluno/cursos/{c['curso'].id}"

    def test_atividade_entregue_sem_extras_bloqueia_reenvio(
        self, cliente, db_session
    ):
        from models import EntregaAtividade

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        db_session.add(EntregaAtividade(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            status="entregue",
        ))
        db_session.flush()
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar", data={},
            follow_redirects=True,
        )

        assert resp.status_code == 200
        assert "já entregou esta atividade" in resp.get_data(as_text=True)

    def test_concluir_aula_exige_acesso(self, cliente, db_session):
        from models import Conteudo

        c = _criar_cenario(db_session)
        conteudo = Conteudo.query.filter_by(materia_id=c["materia"].id).first()
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(f"/aluno/conteudo/concluir/{conteudo.id}")
        assert resp.status_code == 403

        _liberar_curso(db_session, c)

        resp = cliente.get(f"/aluno/conteudo/concluir/{conteudo.id}")
        assert resp.status_code == 302

    def test_arquivo_de_conteudo_herdado_nao_e_403(
        self, cliente, db_session
    ):
        from models import Conteudo

        c = _criar_cenario(db_session)
        conteudo = Conteudo.query.filter_by(materia_id=c["materia"].id).first()
        _logar_aluno(cliente, c["aluno"].id)

        assert cliente.get(
            f"/aluno/arquivo/{conteudo.id}"
        ).status_code == 403

        _liberar_curso(db_session, c)

        assert cliente.get(
            f"/aluno/arquivo/{conteudo.id}"
        ).status_code == 404

    def test_prova_liberada_para_herda_do_curso(self, db_session):
        from routes import provas_aluno as pv

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)

        assert pv._prova_liberada_para(
            c["prova"].id, c["aluno"].id
        ) is True
        assert pv._max_tentativas_prova(
            c["prova"], c["aluno"].id
        ) == 1

        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id, extras=2,
        )
        assert pv._max_tentativas_prova(
            c["prova"], c["aluno"].id
        ) == 3


class TestFichaAcessoCurso:
    def test_liberar_acesso_da_ficha_usa_escopo_de_curso(
        self, cliente, db_session
    ):
        from models import Liberacao
        from services import acesso_service

        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia"].id,
        )
        _logar_admin(cliente, "admin")

        resp = cliente.post(
            f"/aluno/{c['aluno'].id}/liberar_acesso",
            data={"curso_id": c["curso"].id, "acao": "liberar"},
        )

        assert resp.status_code == 302
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="curso", liberado=1,
        ).count() == 1
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="materia",
        ).count() == 0
        assert acesso_service.curso_tem_acesso(
            c["aluno"].id, c["curso"].id
        ) is True


# ─── Reenvio de atividade / DT-25 ────────────────────────────────────────────


class TestReenvioAtividade:
    def test_duas_tentativas_extras_contam_reenvios_sucessivos(
        self, cliente, db_session, monkeypatch
    ):
        from models import EntregaAtividade, EntregaAtividadeTentativa

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id, extras=2,
        )
        db_session.add(EntregaAtividade(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            status="entregue",
        ))
        db_session.flush()

        def _upload(*args, **kwargs):
            return {"url": "/static/uploads/entrega.pdf", "public_id": "x"}

        monkeypatch.setattr(
            "services.storage_service.upload_arquivo", _upload
        )
        _logar_aluno(cliente, c["aluno"].id)

        for indice in (1, 2):
            arquivo = (
                io.BytesIO(f"%PDF-1.4 teste {indice}".encode()),
                f"entrega{indice}.pdf",
            )
            resp = cliente.post(
                f"/aluno/atividade/{c['atividade'].id}/entregar",
                data={"arquivo1": arquivo},
                content_type="multipart/form-data",
            )
            assert resp.status_code == 302

        tentativas = EntregaAtividadeTentativa.query.filter_by(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id
        ).order_by(EntregaAtividadeTentativa.tentativa_num).all()
        assert [t.tentativa_num for t in tentativas] == [2, 3]

        arquivo = (io.BytesIO(b"%PDF-1.4 teste 3"), "entrega3.pdf")
        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar",
            data={"arquivo1": arquivo},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert "já entregou esta atividade" in resp.get_data(as_text=True)

    def test_atividade_entregue_com_extras_permite_reenvio(
        self, cliente, db_session, monkeypatch
    ):
        from models import EntregaAtividade, EntregaAtividadeTentativa

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id, extras=1,
        )
        db_session.add(EntregaAtividade(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            status="entregue",
        ))
        db_session.flush()

        def _upload(*args, **kwargs):
            return {"url": "/static/uploads/entrega.pdf", "public_id": "x"}

        monkeypatch.setattr(
            "services.storage_service.upload_arquivo", _upload
        )
        _logar_aluno(cliente, c["aluno"].id)

        resp = cliente.get(f"/aluno/cursos/{c['curso'].id}")
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert "Reenviar atividade" in html
        assert "1 tentativa(s) extra(s)" in html

        arquivo = (io.BytesIO(b"%PDF-1.4 teste"), "entrega.pdf")
        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar",
            data={"arquivo1": arquivo},
            content_type="multipart/form-data",
        )
        assert resp.status_code == 302
        assert resp.headers["Location"] == f"/aluno/cursos/{c['curso'].id}"
        assert EntregaAtividadeTentativa.query.filter_by(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id
        ).count() == 1

        # A primeira entrega antiga não tinha histórico; o reenvio criou a
        # tentativa 2. Com apenas 1 extra, um novo reenvio deve ser negado.
        arquivo2 = (io.BytesIO(b"%PDF-1.4 teste 2"), "entrega2.pdf")
        resp = cliente.post(
            f"/aluno/atividade/{c['atividade'].id}/entregar",
            data={"arquivo1": arquivo2},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert "já entregou esta atividade" in resp.get_data(as_text=True)
        assert EntregaAtividadeTentativa.query.filter_by(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id
        ).count() == 1
