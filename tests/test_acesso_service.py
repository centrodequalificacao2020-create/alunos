"""Testes da camada de acesso ao conteúdo (Sprints 1, 2 e 3)."""
from __future__ import annotations

import pytest

from services import acesso_service as svc


def _criar_cenario(db_session):
    from models import (
        Aluno, Atividade, Conteudo, Curso, CursoMateria, Exercicio,
        Materia, Matricula, Modulo, Prova,
    )

    curso = Curso(nome="Curso de Teste", tipo="Técnico")
    db_session.add(curso)
    db_session.flush()

    aluno = Aluno(nome="Aluno Teste", cpf="111.222.333-44", curso_id=curso.id)
    db_session.add(aluno)
    db_session.flush()

    matricula = Matricula(
        aluno_id=aluno.id, curso_id=curso.id, status="ATIVA",
        data_matricula="2026-01-01",
    )
    db_session.add(matricula)

    materia_a = Materia(nome="Matéria A", curso_id=curso.id, ativa=1)
    materia_b = Materia(nome="Matéria B", curso_id=curso.id, ativa=1)
    db_session.add_all([materia_a, materia_b])
    db_session.flush()
    db_session.add_all([
        CursoMateria(curso_id=curso.id, materia_id=materia_a.id),
        CursoMateria(curso_id=curso.id, materia_id=materia_b.id),
    ])

    modulo_i = Modulo(materia_id=materia_a.id, nome="Módulo I", ordem=1)
    modulo_ii = Modulo(materia_id=materia_a.id, nome="Módulo II", ordem=2)
    db_session.add_all([modulo_i, modulo_ii])
    db_session.flush()

    db_session.add_all([
        Conteudo(
            titulo="Aula 1", materia_id=materia_a.id,
            modulo="Módulo I", modulo_id=modulo_i.id,
        ),
        Conteudo(
            titulo="Aula 2", materia_id=materia_a.id,
            modulo="Módulo II", modulo_id=modulo_ii.id,
        ),
    ])

    prova = Prova(
        titulo="Prova 1", curso_id=curso.id, materia_id=materia_a.id,
        ativa=1, tentativas=1,
    )
    exercicio = Exercicio(
        titulo="Exercício 1", materia_id=materia_a.id,
        ativo=1, tentativas=1, ordem=1,
    )
    atividade = Atividade(
        titulo="Atividade 1", curso_id=curso.id,
        materia_id=materia_a.id, ativa=1,
    )
    db_session.add_all([prova, exercicio, atividade])
    db_session.flush()

    return {
        "curso": curso,
        "aluno": aluno,
        "matricula": matricula,
        "materia_a": materia_a,
        "materia_b": materia_b,
        "modulo_i": modulo_i,
        "modulo_ii": modulo_ii,
        "prova": prova,
        "exercicio": exercicio,
        "atividade": atividade,
    }


def _liberar(
    db_session, aluno_id, curso_id, escopo, referencia_id,
    liberado=1, extras=0, por="Teste", em="2026-01-01 10:00:00",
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
        liberado_em=em,
    )
    db_session.add(registro)
    db_session.flush()
    return registro


def _liberar_curso(db_session, c, liberado=1):
    return _liberar(
        db_session, c["aluno"].id, c["curso"].id, "curso",
        c["curso"].id, liberado=liberado,
    )


class TestCursoTemAcesso:
    def test_sem_liberacao_nega_acesso(self, db_session):
        c = _criar_cenario(db_session)
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is False

    def test_materia_liberada_concede_acesso(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is True

    def test_prova_liberada_concede_acesso(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is True

    def test_exercicio_liberado_concede_acesso(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id,
        )
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is True

    def test_atividade_liberada_concede_acesso(self, db_session):
        """Regressão: atividade liberada antes ficava inacessível no portal."""
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id,
        )
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is True

    def test_liberado_zero_nao_concede_acesso(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id, liberado=0,
        )
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is False


class TestPoliticaAcesso:
    def test_politica_aberta_libera_tudo_para_matricula_ativa(
        self, db_session
    ):
        c = _criar_cenario(db_session)
        c["curso"].politica_acesso = "aberta"
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.curso.permitido is True
        assert acesso.curso.origem == svc.ORIGEM_POLITICA
        assert acesso.curso.explicito is False
        assert all(
            decisao.permitido
            for decisao in list(acesso.materias.values())
            + list(acesso.modulos.values())
            + list(acesso.conteudos.values())
            + list(acesso.provas.values())
            + list(acesso.exercicios.values())
            + list(acesso.atividades.values())
        )
        assert acesso.resumo()["status"] == svc.STATUS_LIBERADO

    def test_bloqueio_explicito_vence_politica_aberta(self, db_session):
        c = _criar_cenario(db_session)
        c["curso"].politica_acesso = "aberta"
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id, liberado=0,
        )
        db_session.flush()

        assert svc.pode_acessar_conteudo(
            c["aluno"].id, c["modulo_i"].conteudos[0].id
        ) is False
        assert svc.pode_acessar_conteudo(
            c["aluno"].id, c["modulo_ii"].conteudos[0].id
        ) is True

    def test_politica_manual_continua_negando(self, db_session):
        c = _criar_cenario(db_session)
        assert c["curso"].politica_acesso == "manual"
        assert svc.curso_tem_acesso(c["aluno"].id, c["curso"].id) is False


class TestResumoMatricula:
    def test_resumo_bloqueado(self, db_session):
        c = _criar_cenario(db_session)
        resumo = svc.resumo_matricula(c["aluno"].id, c["curso"].id)
        assert resumo["status"] == svc.STATUS_BLOQUEADO
        assert resumo["tem_acesso"] is False
        assert resumo["materias_total"] == 2
        assert resumo["materias_com_conteudo"] == 1
        assert resumo["aulas_total"] == 2
        assert resumo["provas_total"] == 1
        assert resumo["exercicios_total"] == 1
        assert resumo["atividades_total"] == 1
        assert resumo["liberados"] == 0
        assert resumo["total_recursos"] == 5

    def test_resumo_parcial_e_liberado(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id,
        )

        resumo = svc.resumo_matricula(c["aluno"].id, c["curso"].id)
        assert resumo["status"] == svc.STATUS_PARCIAL
        assert resumo["materias_liberadas"] == 1
        assert resumo["aulas_liberadas"] == 2
        assert resumo["liberados"] == 4

        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_b"].id,
        )
        resumo = svc.resumo_matricula(c["aluno"].id, c["curso"].id)
        assert resumo["status"] == svc.STATUS_LIBERADO
        assert resumo["liberados"] == 5

    def test_resumo_modulo_liberado_e_parcial(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id,
        )
        resumo = svc.resumo_matricula(c["aluno"].id, c["curso"].id)
        assert resumo["status"] == svc.STATUS_PARCIAL
        assert resumo["tem_acesso"] is True
        assert resumo["aulas_liberadas"] == 1

    def test_ultima_alteracao(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id, por="Admin Um",
            em="2026-02-01 09:00:00",
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_b"].id, por="Admin Dois",
            em="2026-03-01 09:00:00",
        )
        resumo = svc.resumo_matricula(c["aluno"].id, c["curso"].id)
        assert resumo["ultima_alteracao_em"] == "2026-03-01 09:00:00"
        assert resumo["ultima_alteracao_por"] == "Admin Dois"


class TestExtraTentativas:
    def test_nao_permite_sem_liberacao(self, db_session):
        c = _criar_cenario(db_session)
        assert svc.definir_extra_tentativas(
            c["aluno"].id, "prova", c["prova"].id, 2
        ) is None

    def test_atualiza_e_limita_intervalo(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )

        registro = svc.definir_extra_tentativas(
            c["aluno"].id, "prova", c["prova"].id, 3
        )
        assert registro.extra_tentativas == 3
        assert registro.curso_id == c["curso"].id

        registro = svc.definir_extra_tentativas(
            c["aluno"].id, "prova", c["prova"].id, -10
        )
        assert registro.extra_tentativas == 0

        registro = svc.definir_extra_tentativas(
            c["aluno"].id, "prova", c["prova"].id, 999
        )
        assert registro.extra_tentativas == 99

    def test_tipo_invalido_retorna_none(self, db_session):
        c = _criar_cenario(db_session)
        assert svc.definir_extra_tentativas(
            c["aluno"].id, "modulo", 1, 2
        ) is None


class TestRemoverLiberacoes:
    def test_remove_todas_as_liberacoes_do_curso(self, db_session):
        from models import Curso, Liberacao

        c = _criar_cenario(db_session)
        outro_curso = Curso(nome="Outro Curso")
        db_session.add(outro_curso)
        db_session.flush()

        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "curso",
            c["curso"].id,
        )
        # Linha de outro curso não pode ser removida.
        _liberar(
            db_session, c["aluno"].id, outro_curso.id, "materia",
            c["materia_a"].id,
        )

        svc.remover_liberacoes_curso(c["aluno"].id, c["curso"].id)
        db_session.flush()

        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=outro_curso.id
        ).count() == 1

    def test_preserva_exercicio_compartilhado_com_outro_curso(self, db_session):
        from models import (
            Curso, CursoMateria, Liberacao, Matricula,
        )
        c = _criar_cenario(db_session)
        outro_curso = Curso(nome="Outro Curso com Matéria Compartilhada")
        db_session.add(outro_curso)
        db_session.flush()
        db_session.add_all([
            CursoMateria(
                curso_id=outro_curso.id, materia_id=c["materia_a"].id,
            ),
            Matricula(
                aluno_id=c["aluno"].id, curso_id=outro_curso.id,
                status="ATIVA", data_matricula="2026-02-01",
            ),
        ])
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id,
        )
        _liberar(
            db_session, c["aluno"].id, outro_curso.id, "exercicio",
            c["exercicio"].id,
        )
        db_session.flush()

        svc.remover_liberacoes_curso(c["aluno"].id, c["curso"].id)
        db_session.flush()

        # O exercício continua acessível pelo outro curso do aluno.
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=outro_curso.id,
            escopo="exercicio", referencia_id=c["exercicio"].id,
        ).count() == 1


# ─── Herança e precedência (Sprints 2/3) ─────────────────────────────────────


class TestHeranca:
    def test_curso_liberado_libera_toda_a_arvore(self, db_session):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.ativo is True
        assert acesso.curso.permitido is True
        assert acesso.curso.explicito is True
        assert acesso.curso.origem == svc.ORIGEM_CURSO

        for materia in (c["materia_a"], c["materia_b"]):
            decisao = acesso.decisao("materia", materia.id)
            assert decisao.permitido is True
            assert decisao.explicito is False
            assert decisao.origem == svc.ORIGEM_CURSO

        for decisao in acesso.conteudos.values():
            assert decisao.permitido is True
            assert decisao.origem == svc.ORIGEM_CURSO

        for tipo, item in (
            ("prova", c["prova"]),
            ("exercicio", c["exercicio"]),
            ("atividade", c["atividade"]),
        ):
            assert acesso.decisao(tipo, item.id).permitido is True
            assert acesso.decisao(tipo, item.id).explicito is False

        resumo = acesso.resumo()
        assert resumo["status"] == svc.STATUS_LIBERADO
        assert resumo["liberados"] == resumo["total_recursos"] == 5
        assert resumo["aulas_liberadas"] == 2

    def test_materia_liberada_libera_filhos_mas_nao_outra_materia(
        self, db_session
    ):
        from models import Conteudo, Modulo

        c = _criar_cenario(db_session)
        modulo_b = Modulo(materia_id=c["materia_b"].id, nome="Módulo B")
        db_session.add(modulo_b)
        db_session.flush()
        conteudo_b = Conteudo(
            titulo="Aula B", materia_id=c["materia_b"].id,
            modulo="Módulo B", modulo_id=modulo_b.id,
        )
        db_session.add(conteudo_b)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.decisao("materia", c["materia_a"].id).permitido is True
        assert acesso.decisao("materia", c["materia_b"].id).permitido is False
        assert acesso.decisao(
            "materia", c["materia_b"].id
        ).origem == svc.ORIGEM_PADRAO

        for tipo, item in (
            ("prova", c["prova"]),
            ("exercicio", c["exercicio"]),
            ("atividade", c["atividade"]),
        ):
            decisao = acesso.decisao(tipo, item.id)
            assert decisao.permitido is True
            assert decisao.origem == svc.ORIGEM_MATERIA

        assert svc.pode_acessar_conteudo(
            c["aluno"].id, c["exercicio"].id
        ) is False  # id de exercício não é conteúdo
        aula_a = db_session.query(Conteudo).filter_by(
            materia_id=c["materia_a"].id
        ).first()
        assert svc.pode_acessar_conteudo(c["aluno"].id, aula_a.id) is True
        assert svc.pode_acessar_conteudo(
            c["aluno"].id, conteudo_b.id
        ) is False
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", c["prova"].id
        ) is True

        assert acesso.resumo()["status"] == svc.STATUS_PARCIAL

    def test_item_bloqueado_vence_materia_liberada(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id, liberado=0,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        decisao = acesso.decisao("prova", c["prova"].id)

        assert decisao.permitido is False
        assert decisao.explicito is True
        assert decisao.origem == svc.ORIGEM_ITEM
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", c["prova"].id
        ) is False
        # O bloqueio específico não atinge os irmãos.
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "exercicio", c["exercicio"].id
        ) is True

    def test_item_liberado_vence_materia_bloqueada(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.decisao("materia", c["materia_a"].id).permitido is False
        assert acesso.decisao(
            "exercicio", c["exercicio"].id
        ).permitido is True
        assert acesso.decisao(
            "exercicio", c["exercicio"].id
        ).origem == svc.ORIGEM_ITEM
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "exercicio", c["exercicio"].id
        ) is True
        assert acesso.tem_acesso is True

    def test_bloqueio_do_curso_vence_materia_liberada(self, db_session):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c, liberado=0)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        # A matéria é mais específica que o curso e vence.
        assert acesso.decisao("materia", c["materia_a"].id).permitido is True
        assert acesso.decisao("materia", c["materia_b"].id).permitido is False
        assert acesso.decisao(
            "materia", c["materia_b"].id
        ).origem == svc.ORIGEM_CURSO

    def test_modulo_herda_a_materia(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        decisao = acesso.modulos[c["modulo_i"].id]

        assert decisao.permitido is True
        assert decisao.origem == svc.ORIGEM_MATERIA
        assert decisao.rotulo_origem == "Herdado da matéria"

        aula = next(
            conteudo for conteudo in acesso.conteudos_lista
            if conteudo.modulo_id == c["modulo_i"].id
        )
        assert acesso.decisao(
            "conteudo", aula.id
        ).permitido is True
        assert acesso.decisao(
            "conteudo", aula.id
        ).rotulo_origem == "Herdado da matéria"

    def test_modulo_liberado_libera_somente_suas_aulas(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        aula_i = c["modulo_i"].conteudos[0]
        aula_ii = c["modulo_ii"].conteudos[0]

        assert acesso.decisao("modulo", c["modulo_i"].id).permitido is True
        assert acesso.decisao(
            "modulo", c["modulo_i"].id
        ).origem == svc.ORIGEM_MODULO
        assert acesso.decisao("conteudo", aula_i.id).permitido is True
        assert acesso.decisao(
            "conteudo", aula_i.id
        ).origem == svc.ORIGEM_MODULO
        assert acesso.decisao("modulo", c["modulo_ii"].id).permitido is False
        assert acesso.decisao("conteudo", aula_ii.id).permitido is False

    def test_modulo_bloqueado_vence_materia_liberada(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id, liberado=0,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.decisao(
            "conteudo", c["modulo_i"].conteudos[0].id
        ).permitido is False
        assert acesso.decisao(
            "conteudo", c["modulo_ii"].conteudos[0].id
        ).permitido is True

    def test_aula_liberada_vence_modulo_bloqueado(self, db_session):
        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id, liberado=0,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "conteudo",
            c["modulo_i"].conteudos[0].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.decisao(
            "conteudo", c["modulo_i"].conteudos[0].id
        ).permitido is True
        assert acesso.decisao(
            "conteudo", c["modulo_i"].conteudos[0].id
        ).origem == svc.ORIGEM_ITEM

    def test_aula_de_modulo_inativo_herda_materia(self, db_session):
        c = _criar_cenario(db_session)
        c["modulo_i"].ativo = 0
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        aula = c["modulo_i"].conteudos[0]

        assert c["modulo_i"].id not in acesso.modulos
        assert acesso.decisao("conteudo", aula.id).permitido is True
        assert acesso.decisao(
            "conteudo", aula.id
        ).origem == svc.ORIGEM_MATERIA

    def test_modulo_libera_avaliacoes_vinculadas(self, db_session):
        from models import Prova

        c = _criar_cenario(db_session)
        c["prova"].modulo_id = c["modulo_i"].id
        c["exercicio"].modulo_id = c["modulo_i"].id
        c["atividade"].modulo_id = c["modulo_i"].id
        outra_prova = Prova(
            titulo="Prova do Módulo II", curso_id=c["curso"].id,
            materia_id=c["materia_a"].id, modulo_id=c["modulo_ii"].id,
            ativa=1, tentativas=1,
        )
        db_session.add(outra_prova)
        db_session.flush()

        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id,
        )
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        for tipo, item in (
            ("prova", c["prova"]),
            ("exercicio", c["exercicio"]),
            ("atividade", c["atividade"]),
        ):
            decisao = acesso.decisao(tipo, item.id)
            assert decisao.permitido is True
            assert decisao.origem == svc.ORIGEM_MODULO

        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", c["prova"].id
        ) is True
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", outra_prova.id
        ) is False

    def test_modulo_bloqueado_vence_materia_para_avaliacoes(
        self, db_session
    ):
        c = _criar_cenario(db_session)
        c["prova"].modulo_id = c["modulo_i"].id
        db_session.flush()
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id, liberado=0,
        )
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)

        assert acesso.decisao("prova", c["prova"].id).permitido is False
        assert acesso.decisao(
            "prova", c["prova"].id
        ).origem == svc.ORIGEM_MODULO
        assert acesso.decisao(
            "exercicio", c["exercicio"].id
        ).permitido is True

    def test_avaliacao_com_modulo_de_outra_materia_ignora_vinculo(
        self, db_session
    ):
        c = _criar_cenario(db_session)
        # O módulo pertence à matéria A, mas a prova é da matéria B.
        c["prova"].modulo_id = c["modulo_i"].id
        c["prova"].materia_id = c["materia_b"].id
        db_session.flush()
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_i"].id,
        )

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        assert acesso.decisao("prova", c["prova"].id).permitido is False

    def test_matricula_inativa_nega_tudo_mesmo_com_liberacoes(
        self, db_session
    ):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        c["matricula"].status = "TRANCADA"
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        assert acesso.ativo is False
        assert acesso.tem_acesso is False
        assert acesso.curso.permitido is False
        assert acesso.curso.origem == svc.ORIGEM_MATRICULA
        assert all(
            decisao.permitido is False
            for decisao in list(acesso.materias.values())
            + list(acesso.modulos.values())
            + list(acesso.conteudos.values())
            + list(acesso.provas.values())
            + list(acesso.exercicios.values())
            + list(acesso.atividades.values())
        )
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", c["prova"].id
        ) is False
        assert svc.resumo_matricula(
            c["aluno"].id, c["curso"].id
        )["status"] == svc.STATUS_BLOQUEADO

    def test_sem_matricula_nega_tudo(self, db_session):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        db_session.delete(c["matricula"])
        db_session.flush()

        acesso = svc.resolver_acesso(c["aluno"].id, c["curso"].id)
        assert acesso.matricula is None
        assert acesso.ativo is False
        assert acesso.tem_acesso is False
        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "exercicio", c["exercicio"].id
        ) is False

    def test_item_inativo_nao_e_acessivel_nem_herdado(self, db_session):
        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        c["prova"].ativa = 0
        db_session.flush()

        assert svc.pode_realizar_avaliacao(
            c["aluno"].id, "prova", c["prova"].id
        ) is False


class TestTentativasDisponiveis:
    def test_prova_base_mais_extras(self, db_session):
        from models import RespostaProva

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "prova", c["prova"].id
        ) == 1

        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id, extras=2,
        )
        assert svc.limite_tentativas(
            c["aluno"].id, "prova", c["prova"].id
        ) == 3
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "prova", c["prova"].id
        ) == 3

        db_session.add(RespostaProva(
            aluno_id=c["aluno"].id, prova_id=c["prova"].id,
            tentativa_num=1,
        ))
        db_session.flush()
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "prova", c["prova"].id
        ) == 2

    def test_exercicio_base_mais_extras(self, db_session):
        c = _criar_cenario(db_session)
        c["exercicio"].tentativas = 2
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "exercicio",
            c["exercicio"].id, extras=1,
        )

        assert svc.limite_tentativas(
            c["aluno"].id, "exercicio", c["exercicio"].id
        ) == 3
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "exercicio", c["exercicio"].id
        ) == 3

    def test_atividade_base_um_mais_reenvios(self, db_session):
        from models import EntregaAtividade, EntregaAtividadeTentativa

        c = _criar_cenario(db_session)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "atividade",
            c["atividade"].id, extras=1,
        )

        assert svc.tentativas_disponiveis(
            c["aluno"].id, "atividade", c["atividade"].id
        ) == 2

        db_session.add(EntregaAtividade(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            status="entregue",
        ))
        db_session.flush()
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "atividade", c["atividade"].id
        ) == 1

        # O histórico passa a contar cada envio (DT-25).
        db_session.add(EntregaAtividadeTentativa(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            tentativa_num=1, status="entregue",
        ))
        db_session.flush()
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "atividade", c["atividade"].id
        ) == 1

        db_session.add(EntregaAtividadeTentativa(
            aluno_id=c["aluno"].id, atividade_id=c["atividade"].id,
            tentativa_num=2, status="entregue",
        ))
        db_session.flush()
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "atividade", c["atividade"].id
        ) == 0

    def test_item_bloqueado_retorna_zero(self, db_session):
        c = _criar_cenario(db_session)
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "prova", c["prova"].id
        ) == 0
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "tipo-invalido", c["prova"].id
        ) == 0


class TestAplicarLote:
    def test_lote_invalido_nao_aplica_nada(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "materia", "id": c["materia_a"].id,
             "acao": "liberar"},
            {"escopo": "prova", "id": 999999, "acao": "liberar"},
        ])
        db_session.flush()

        assert resultado.ok is False
        assert resultado.aplicadas == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id
        ).count() == 0

    def test_lote_libera_e_herdar_remove_override(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "materia", "id": c["materia_a"].id,
             "acao": "liberar"},
            {"escopo": "prova", "id": c["prova"].id,
             "acao": "liberar", "extra_tentativas": 2},
        ])
        db_session.flush()

        assert resultado.ok is True
        assert resultado.aplicadas == 2
        assert resultado.acesso.decisao(
            "materia", c["materia_a"].id
        ).permitido is True
        prova = Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).first()
        assert prova.liberado == 1
        assert prova.extra_tentativas == 2

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "prova", "id": c["prova"].id, "acao": "herdar"},
        ])
        db_session.flush()

        assert resultado.ok is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).count() == 0
        # Volta a herdar da matéria liberada.
        assert resultado.acesso.decisao(
            "prova", c["prova"].id
        ).permitido is True

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "materia", "id": c["materia_a"].id,
             "acao": "herdar"},
        ])
        db_session.flush()
        assert resultado.ok is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="materia", referencia_id=c["materia_a"].id,
        ).count() == 0
        assert resultado.acesso.decisao(
            "materia", c["materia_a"].id
        ).permitido is False

    def test_lote_libera_modulo_e_aula(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "modulo", "id": c["modulo_i"].id,
             "acao": "liberar"},
            {"escopo": "conteudo", "id": c["modulo_ii"].conteudos[0].id,
             "acao": "liberar"},
        ])
        db_session.flush()

        assert resultado.ok is True
        assert resultado.aplicadas == 2
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo_i"].id,
        ).count() == 1
        assert resultado.acesso.decisao(
            "conteudo", c["modulo_i"].conteudos[0].id
        ).permitido is True
        assert resultado.acesso.decisao(
            "conteudo", c["modulo_ii"].conteudos[0].id
        ).permitido is True

    def test_lote_recursivo_ajusta_overrides_dos_filhos(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        c["prova"].modulo_id = c["modulo_i"].id
        c["exercicio"].modulo_id = c["modulo_i"].id
        aula_i = c["modulo_i"].conteudos[0]
        for escopo, ref in (
            ("modulo", c["modulo_i"].id),
            ("conteudo", aula_i.id),
            ("prova", c["prova"].id),
            ("exercicio", c["exercicio"].id),
        ):
            _liberar(
                db_session, c["aluno"].id, c["curso"].id, escopo, ref,
                liberado=0,
            )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "modulo",
            c["modulo_ii"].id, liberado=1,
        )
        db_session.flush()

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "modulo", "id": c["modulo_i"].id,
             "acao": "liberar", "recursivo": True},
        ])
        db_session.flush()

        assert resultado.ok is True
        for escopo, ref in (
            ("modulo", c["modulo_i"].id),
            ("conteudo", aula_i.id),
            ("prova", c["prova"].id),
            ("exercicio", c["exercicio"].id),
        ):
            registro = Liberacao.query.filter_by(
                aluno_id=c["aluno"].id, curso_id=c["curso"].id,
                escopo=escopo, referencia_id=ref,
            ).one()
            assert registro.liberado == 1
        # O módulo irmão não foi tocado.
        irmao = Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo_ii"].id,
        ).one()
        assert irmao.liberado == 1

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "modulo", "id": c["modulo_i"].id,
             "acao": "herdar", "recursivo": True},
        ])
        db_session.flush()

        assert resultado.ok is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo_i"].id,
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="conteudo", referencia_id=aula_i.id,
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="exercicio", referencia_id=c["exercicio"].id,
        ).count() == 0
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="modulo", referencia_id=c["modulo_ii"].id,
        ).count() == 1

    def test_extra_em_item_herdado_cria_override(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "prova", "id": c["prova"].id,
             "acao": "liberar", "extra_tentativas": 3},
        ])
        db_session.flush()

        assert resultado.ok is True
        registro = Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).first()
        assert registro is not None
        assert registro.liberado == 1
        assert registro.extra_tentativas == 3
        assert svc.tentativas_disponiveis(
            c["aluno"].id, "prova", c["prova"].id
        ) == 4

    def test_herdar_curso_limpa_todos_os_overrides(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "materia",
            c["materia_a"].id,
        )
        _liberar(
            db_session, c["aluno"].id, c["curso"].id, "prova",
            c["prova"].id,
        )

        alteracoes = [
            {"escopo": "curso", "id": c["curso"].id, "acao": "herdar"},
            {"escopo": "materia", "id": c["materia_a"].id,
             "acao": "herdar"},
            {"escopo": "prova", "id": c["prova"].id, "acao": "herdar"},
        ]
        resultado = svc.aplicar_lote(
            c["aluno"].id, c["curso"].id, alteracoes
        )
        db_session.flush()

        assert resultado.ok is True
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id
        ).count() == 0
        assert resultado.acesso.tem_acesso is False

    def test_lote_exige_matricula(self, db_session):
        c = _criar_cenario(db_session)
        db_session.delete(c["matricula"])
        db_session.flush()

        resultado = svc.aplicar_lote(c["aluno"].id, c["curso"].id, [
            {"escopo": "materia", "id": c["materia_a"].id,
             "acao": "liberar"},
        ])
        assert resultado.ok is False
        assert "matrícula" in resultado.erros[0].lower()

    def test_definir_extra_em_item_herdado_cria_registro(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        _liberar_curso(db_session, c)

        registro = svc.definir_extra_tentativas(
            c["aluno"].id, "prova", c["prova"].id, 4,
        )
        db_session.flush()

        assert registro is not None
        assert registro.liberado == 1
        assert registro.extra_tentativas == 4
        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id,
            escopo="prova", referencia_id=c["prova"].id,
        ).count() == 1

    def test_remover_liberacoes_materia_remove_filhos(self, db_session):
        from models import Liberacao

        c = _criar_cenario(db_session)
        for escopo, ref in (
            ("materia", c["materia_a"].id),
            ("modulo", c["modulo_i"].id),
            ("conteudo", c["modulo_i"].conteudos[0].id),
            ("prova", c["prova"].id),
            ("exercicio", c["exercicio"].id),
            ("atividade", c["atividade"].id),
        ):
            _liberar(
                db_session, c["aluno"].id, c["curso"].id, escopo, ref
            )

        svc.remover_liberacoes_materia(c["materia_a"].id)
        db_session.flush()

        assert Liberacao.query.filter_by(
            aluno_id=c["aluno"].id, curso_id=c["curso"].id
        ).count() == 0
