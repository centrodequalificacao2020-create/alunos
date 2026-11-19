"""Catálogo de conteúdos: agrupamento, filtros e persistência.

A rota ``/conteudos`` concentrava validação, upload, resolução de módulo,
agrupamento e renderização. Este service separa essas responsabilidades:

- ``listar_catalogo`` monta a árvore curso → matéria → módulo → aula;
- ``opcoes_formulario`` prepara os selects e o JSON de cascata;
- ``criar``/``atualizar``/``excluir`` cuidam da persistência e do storage.

A rota fica apenas com HTTP (request, flash, redirect), seguindo o padrão
dos demais services do projeto.
"""
from __future__ import annotations

import logging
import os
import unicodedata
from collections import OrderedDict

from flask import current_app
from sqlalchemy.orm import joinedload

from db import db
from models import (
    Conteudo,
    Curso,
    Liberacao,
    Materia,
    Modulo,
    ProgressoAula,
)
from security import extensao_permitida
from services import storage_service

logger = logging.getLogger(__name__)

LIMITE_TITULO = 200
LIMITE_MODULO = 120
LIMITE_VIDEO = 300

# Módulos legados (texto livre sem ``modulo_id``) ficam no fim do grupo.
ORDEM_SEM_MODULO = 10**9


def chave_normalizada(texto: str) -> str:
    """Chave de comparação para nomes de módulo.

    Acentuação, caixa e espaços não devem criar um módulo novo quando o
    usuário digita "Módulo 1", "modulo 1" ou " MÓDULO   1 ".
    """
    texto = unicodedata.normalize("NFKD", (texto or "").strip())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.casefold().split())


def _inteiro(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _validar_tamanho(valor: str, limite: int, rotulo: str) -> None:
    if len(valor) > limite:
        raise ValueError(
            f"{rotulo} deve ter no máximo {limite} caracteres."
        )


def _materia_do_form(form):
    materia_id = _inteiro(form.get("materia_id"))
    if not materia_id:
        raise ValueError("Selecione a matéria.")
    materia = db.session.get(Materia, materia_id)
    if materia is None:
        raise ValueError("Matéria inválida.")
    return materia


def resolver_modulo(
    materia_id, modulo_id=None, nome=None, criar: bool = True
) -> Modulo | None:
    """Resolve um módulo por id ou por nome normalizado.

    ``modulo_id`` tem precedência. Quando só o nome é informado, reutiliza
    um módulo existente da mesma matéria (ignorando acento/caixa) ou cria
    um novo com a próxima ``ordem``.
    """
    materia_id = _inteiro(materia_id)
    if not materia_id:
        return None

    bruto = "" if modulo_id is None else str(modulo_id).strip()
    modulo_id = _inteiro(bruto)
    if modulo_id:
        modulo = db.session.get(Modulo, modulo_id)
        if modulo is None or modulo.materia_id != materia_id:
            raise ValueError("O módulo selecionado não pertence à matéria.")
        return modulo

    if bruto == "__novo__":
        if not (nome or "").strip():
            raise ValueError("Informe o nome do novo módulo.")
    elif bruto:
        raise ValueError("Módulo inválido.")

    nome = (nome or "").strip()
    if not nome:
        return None
    _validar_tamanho(nome, LIMITE_MODULO, "O nome do módulo")

    chave = chave_normalizada(nome)
    for modulo in Modulo.query.filter_by(materia_id=materia_id).all():
        if chave_normalizada(modulo.nome) == chave:
            return modulo

    if not criar:
        return None

    ultima = (
        db.session.query(db.func.max(Modulo.ordem))
        .filter(Modulo.materia_id == materia_id)
        .scalar()
    )
    modulo = Modulo(
        materia_id=materia_id,
        nome=nome,
        ordem=(int(ultima) + 1) if ultima is not None else 1,
    )
    db.session.add(modulo)
    db.session.flush()
    return modulo


def opcoes_formulario() -> dict:
    """Dados dos selects de filtro e do modal de criação/edição."""
    cursos = Curso.query.order_by(Curso.nome).all()
    materias = Materia.query.order_by(Materia.nome).all()
    modulos = Modulo.query.order_by(Modulo.ordem, Modulo.nome).all()

    cursos_por_id = {curso.id: curso.nome for curso in cursos}
    materias_por_id = {materia.id: materia.nome for materia in materias}

    return {
        "cursos": cursos,
        "materias_json": [
            {
                "id": materia.id,
                "nome": materia.nome,
                "curso_id": materia.curso_id,
                "curso_nome": cursos_por_id.get(materia.curso_id, ""),
                "ativa": materia.ativa,
            }
            for materia in materias
        ],
        "modulos_json": [
            {
                "id": modulo.id,
                "nome": modulo.nome,
                "materia_id": modulo.materia_id,
                "materia_nome": materias_por_id.get(modulo.materia_id, ""),
                "ordem": modulo.ordem or 0,
                "ativo": modulo.ativo,
            }
            for modulo in modulos
        ],
    }


def listar_catalogo(
    q=None, curso_id=None, materia_id=None, modulo_id=None
) -> dict:
    """Monta a árvore do catálogo com os filtros informados.

    A ordenação final é feita em Python porque a ordem didática é
    ``Modulo.ordem`` e, dentro do módulo, a ordem de cadastro (``id``).
    Isso evita depender do ``ORDER BY`` para o agrupamento.
    """
    q = (q or "").strip()
    curso_id = _inteiro(curso_id)
    materia_id = _inteiro(materia_id)
    modulo_id = _inteiro(modulo_id)

    consulta = Conteudo.query.options(
        joinedload(Conteudo.materia).joinedload(Materia.curso),
        joinedload(Conteudo.modulo_obj),
    )
    if curso_id:
        consulta = consulta.join(
            Materia, Conteudo.materia_id == Materia.id
        ).filter(Materia.curso_id == curso_id)
    if materia_id:
        consulta = consulta.filter(Conteudo.materia_id == materia_id)
    if modulo_id:
        consulta = consulta.filter(Conteudo.modulo_id == modulo_id)
    if q:
        termo = f"%{q}%"
        consulta = consulta.filter(
            db.or_(
                Conteudo.titulo.ilike(termo),
                Conteudo.modulo.ilike(termo),
            )
        )

    conteudos = consulta.order_by(Conteudo.id).all()

    cursos: OrderedDict = OrderedDict()
    ids_modulos = set()

    for conteudo in conteudos:
        materia = conteudo.materia
        curso = materia.curso if materia else None

        chave_curso = curso.id if curso else None
        no_curso = cursos.setdefault(
            chave_curso,
            {
                "curso_id": chave_curso,
                "curso_nome": curso.nome if curso else "Sem curso",
                "total_aulas": 0,
                "materias": OrderedDict(),
            },
        )

        chave_materia = materia.id if materia else None
        no_materia = no_curso["materias"].setdefault(
            chave_materia,
            {
                "materia_id": chave_materia,
                "materia_nome": materia.nome if materia else "Sem matéria",
                "total_aulas": 0,
                "modulos": OrderedDict(),
            },
        )

        modulo_obj = conteudo.modulo_obj
        if (
            conteudo.modulo_id
            and modulo_obj is not None
            and modulo_obj.materia_id == conteudo.materia_id
        ):
            chave_modulo = ("modulo", conteudo.modulo_id)
            nome_modulo = modulo_obj.nome
            ordem_modulo = modulo_obj.ordem or 0
            modulo_id_real = modulo_obj.id
            legado = False
            ids_modulos.add(modulo_obj.id)
        else:
            nome_modulo = (conteudo.modulo or "").strip() or "Sem módulo"
            chave_modulo = ("legado", chave_normalizada(nome_modulo))
            ordem_modulo = ORDEM_SEM_MODULO
            modulo_id_real = None
            legado = True

        no_modulo = no_materia["modulos"].setdefault(
            chave_modulo,
            {
                "modulo_id": modulo_id_real,
                "modulo_nome": nome_modulo,
                "ordem": ordem_modulo,
                "legado": legado,
                "conteudos": [],
            },
        )
        no_modulo["conteudos"].append(conteudo)
        no_materia["total_aulas"] += 1
        no_curso["total_aulas"] += 1

    lista_cursos = []
    for no_curso in cursos.values():
        materias_ordenadas = []
        for no_materia in no_curso["materias"].values():
            no_materia["modulos"] = sorted(
                no_materia["modulos"].values(),
                key=lambda modulo: (
                    modulo["ordem"],
                    modulo["modulo_nome"].casefold(),
                ),
            )
            materias_ordenadas.append(no_materia)
        no_curso["materias"] = sorted(
            materias_ordenadas,
            key=lambda materia: materia["materia_nome"].casefold(),
        )
        lista_cursos.append(no_curso)

    lista_cursos.sort(key=lambda curso: curso["curso_nome"].casefold())

    ids_conteudos = [conteudo.id for conteudo in conteudos]
    if ids_conteudos:
        progresso = dict(
            db.session.query(
                ProgressoAula.conteudo_id,
                db.func.count(ProgressoAula.id),
            )
            .filter(ProgressoAula.conteudo_id.in_(ids_conteudos))
            .group_by(ProgressoAula.conteudo_id)
            .all()
        )
        liberacoes = dict(
            db.session.query(
                Liberacao.referencia_id,
                db.func.count(Liberacao.id),
            )
            .filter(
                Liberacao.escopo == "conteudo",
                Liberacao.referencia_id.in_(ids_conteudos),
            )
            .group_by(Liberacao.referencia_id)
            .all()
        )
    else:
        progresso = {}
        liberacoes = {}

    todos_cursos = Curso.query.order_by(Curso.nome).all()
    total_cursos_geral = len(todos_cursos)
    ids_cursos_com_conteudo = {
        curso_id_vinculado
        for (curso_id_vinculado,) in (
            db.session.query(Materia.curso_id)
            .join(Conteudo, Conteudo.materia_id == Materia.id)
            .filter(Materia.curso_id.isnot(None))
            .distinct()
        )
    }

    # Cursos que ainda não têm aula ficam fora da árvore. A seção
    # "Cursos sem conteúdo" usa esta lista para oferecer a ação de
    # cadastrar a primeira aula sem exigir que o usuário adivinhe o
    # caminho pelo modal.
    materias_por_curso = dict(
        db.session.query(Materia.curso_id, db.func.count(Materia.id))
        .filter(Materia.curso_id.isnot(None))
        .group_by(Materia.curso_id)
        .all()
    )
    cursos_vazios = [
        {
            "curso_id": curso.id,
            "curso_nome": curso.nome,
            "total_materias": materias_por_curso.get(curso.id, 0),
        }
        for curso in todos_cursos
        if curso.id not in ids_cursos_com_conteudo
    ]
    if curso_id:
        cursos_vazios = [
            curso
            for curso in cursos_vazios
            if curso["curso_id"] == curso_id
        ]

    return {
        "catalogo": lista_cursos,
        "total_aulas": len(conteudos),
        "total_cursos": len(lista_cursos),
        "total_materias": sum(
            len(curso["materias"]) for curso in lista_cursos
        ),
        "total_modulos": len(ids_modulos),
        "total_aulas_geral": Conteudo.query.count(),
        "total_cursos_geral": total_cursos_geral,
        "cursos_sem_conteudo": (
            total_cursos_geral - len(ids_cursos_com_conteudo)
        ),
        "cursos_vazios": cursos_vazios,
        "progresso_por_conteudo": progresso,
        "liberacoes_por_conteudo": liberacoes,
    }


def criar_conteudo(form, arquivo=None) -> Conteudo:
    """Cria um conteúdo, subindo o arquivo antes de persistir."""
    titulo = (form.get("titulo") or "").strip()
    if not titulo:
        raise ValueError("Informe o título do conteúdo.")
    _validar_tamanho(titulo, LIMITE_TITULO, "O título")

    tem_arquivo = bool(arquivo and arquivo.filename)
    if tem_arquivo and not extensao_permitida(arquivo.filename):
        raise ValueError("Tipo de arquivo não permitido.")

    video = (form.get("video") or "").strip() or None
    if video:
        _validar_tamanho(video, LIMITE_VIDEO, "O link do vídeo")

    materia = _materia_do_form(form)
    modulo = resolver_modulo(
        materia.id,
        modulo_id=form.get("modulo_id"),
        # ``modulo`` mantém compatibilidade com formulários antigos.
        nome=form.get("novo_modulo") or form.get("modulo"),
    )

    url = public_id = None
    if tem_arquivo:
        try:
            resultado = storage_service.upload_arquivo(
                arquivo, pasta="conteudos"
            )
        except Exception:
            # ``resolver_modulo`` pode ter criado um módulo pendente.
            db.session.rollback()
            raise
        url = resultado.get("url")
        public_id = resultado.get("public_id")
        if not url or not public_id:
            if public_id:
                storage_service.deletar_arquivo(public_id)
            db.session.rollback()
            raise RuntimeError(
                "O armazenamento não retornou a URL do arquivo."
            )

    conteudo = Conteudo(
        titulo=titulo,
        materia_id=materia.id,
        # ``Conteudo.modulo`` é legado e tem 60 caracteres; a fonte da
        # verdade é ``modulo_id``.
        modulo=modulo.nome[:60] if modulo else None,
        modulo_id=modulo.id if modulo else None,
        arquivo=url,
        arquivo_public_id=public_id,
        video=video,
    )
    db.session.add(conteudo)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        if public_id:
            storage_service.deletar_arquivo(public_id)
        raise
    return conteudo


def atualizar_conteudo(conteudo, form, arquivo=None) -> Conteudo:
    """Atualiza um conteúdo, permitindo movê-lo de matéria/módulo.

    O arquivo novo é enviado **antes** de qualquer alteração no registro.
    Só depois do commit o arquivo antigo é removido. Se o upload falhar,
    o conteúdo permanece exatamente como estava.
    """
    titulo = (form.get("titulo") or "").strip()
    if not titulo:
        raise ValueError("Informe o título do conteúdo.")
    _validar_tamanho(titulo, LIMITE_TITULO, "O título")

    tem_arquivo = bool(arquivo and arquivo.filename)
    if tem_arquivo and not extensao_permitida(arquivo.filename):
        raise ValueError("Tipo de arquivo não permitido.")

    video = (form.get("video") or "").strip() or None
    if video:
        _validar_tamanho(video, LIMITE_VIDEO, "O link do vídeo")

    materia = _materia_do_form(form)
    modulo = resolver_modulo(
        materia.id,
        modulo_id=form.get("modulo_id"),
        # ``modulo`` mantém compatibilidade com formulários antigos.
        nome=form.get("novo_modulo") or form.get("modulo"),
    )

    novo = None
    if tem_arquivo:
        try:
            novo = storage_service.upload_arquivo(
                arquivo, pasta="conteudos"
            )
        except Exception:
            # ``resolver_modulo`` pode ter criado um módulo pendente.
            db.session.rollback()
            raise
        if not novo or not novo.get("url") or not novo.get("public_id"):
            if novo and novo.get("public_id"):
                storage_service.deletar_arquivo(novo["public_id"])
            db.session.rollback()
            raise RuntimeError(
                "O armazenamento não retornou a URL do arquivo."
            )

    antigo_public_id = conteudo.arquivo_public_id
    antigo_arquivo = conteudo.arquivo

    try:
        conteudo.titulo = titulo
        conteudo.materia_id = materia.id
        conteudo.modulo_id = modulo.id if modulo else None
        # ``Conteudo.modulo`` é legado e tem 60 caracteres; a fonte da
        # verdade é ``modulo_id``.
        conteudo.modulo = modulo.nome[:60] if modulo else None
        conteudo.video = video
        if novo:
            conteudo.arquivo = novo["url"]
            conteudo.arquivo_public_id = novo["public_id"]
        db.session.commit()
    except Exception:
        db.session.rollback()
        if novo and novo.get("public_id"):
            storage_service.deletar_arquivo(novo["public_id"])
        raise

    if novo:
        _remover_arquivo_antigo(antigo_public_id, antigo_arquivo)
    return conteudo


def excluir_conteudo(conteudo) -> None:
    """Remove o conteúdo, seu progresso, liberações e arquivo externo."""
    from services import acesso_service

    acesso_service.remover_liberacoes_item("conteudo", conteudo.id)
    ProgressoAula.query.filter_by(conteudo_id=conteudo.id).delete(
        synchronize_session=False
    )

    public_id = conteudo.arquivo_public_id
    arquivo = conteudo.arquivo

    db.session.delete(conteudo)
    db.session.commit()

    # O arquivo só é removido depois do commit: se o banco falhar, o
    # registro continua íntegro e o arquivo ainda existe.
    _remover_arquivo_antigo(public_id, arquivo)


def _remover_arquivo_antigo(public_id=None, arquivo=None) -> None:
    """Remove o arquivo antigo do storage ou de ``static/uploads``."""
    try:
        if public_id:
            storage_service.deletar_arquivo(public_id)
            return

        if not arquivo or arquivo.startswith(("http://", "https://")):
            return

        raiz = os.path.abspath(current_app.root_path)
        uploads = os.path.abspath(os.path.join(raiz, "static", "uploads"))
        caminho = os.path.abspath(os.path.join(raiz, arquivo))
        if os.path.commonpath([caminho, uploads]) != uploads:
            return
        if os.path.isfile(caminho):
            os.remove(caminho)
    except (OSError, ValueError):
        logger.warning(
            "[conteudos_service] Não foi possível remover o arquivo antigo "
            "public_id=%s arquivo=%s",
            public_id,
            arquivo,
            exc_info=True,
        )
