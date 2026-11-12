from functools import wraps
from flask import session, redirect, flash, current_app, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash

# Perfis reconhecidos pelo sistema
PERFIS_VALIDOS  = {"admin", "administrador", "secretaria", "financeiro", "instrutor"}
ADMIN_PERFIS    = {"administrador", "admin"}
FINAN_PERFIS    = {"administrador", "admin", "financeiro"}
RELATORIO_PERFIS = FINAN_PERFIS | {"secretaria"}
ACADEMICO_PERFIS = ADMIN_PERFIS | {"secretaria"}


def hash_senha(senha: str) -> str:
    return generate_password_hash(senha)


def verificar_senha(senha: str, hashed: str) -> bool:
    return check_password_hash(hashed, senha)


def extensao_permitida(filename: str) -> bool:
    """Valida extensão usando a lista definida em config.py."""
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in current_app.config.get("EXTENSOES_PERMITIDAS", set())


def _is_ajax() -> bool:
    """Detecta requisições que esperam resposta JSON (fetch/XHR)."""
    return (
        request.is_json
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )


def login_required(f):
    """Exige sessão admin ativa. Bloqueia alunos."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if "usuario_id" not in session:
            flash("Faça login para continuar.", "erro")
            return redirect("/login")
        if session.get("perfil") == "aluno":
            return redirect("/aluno/dashboard")
        return f(*args, **kwargs)
    return decorated


def _perfil_required(perfis: set, mensagem: str):
    """Restringe o acesso aos perfis informados.

    Para requisições HTML redireciona para / com flash de erro.
    Para requisições AJAX/JSON retorna 401 ou 403 em JSON,
    evitando que fetch() receba um redirect HTML inesperado.
    """
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if "usuario_id" not in session:
                if _is_ajax():
                    return jsonify({"erro": "Não autenticado."}), 401
                flash("Faça login para continuar.", "erro")
                return redirect("/login")
            if session.get("perfil", "").lower() not in perfis:
                if _is_ajax():
                    return jsonify({"erro": mensagem}), 403
                flash(mensagem, "erro")
                return redirect("/")
            return f(*args, **kwargs)
        return decorated
    return decorator


def financeiro_required(f):
    """Exige perfil admin ou financeiro."""
    return _perfil_required(FINAN_PERFIS, "Acesso restrito ao setor financeiro.")(f)


def relatorio_required(f):
    """Exige perfil admin, financeiro ou secretaria (relatórios comerciais)."""
    return _perfil_required(RELATORIO_PERFIS,
                            "Acesso restrito aos relatórios comerciais.")(f)


def academico_required(f):
    """Exige perfil admin ou secretaria (gestão acadêmica e liberações)."""
    return _perfil_required(ACADEMICO_PERFIS,
                            "Acesso restrito à gestão acadêmica.")(f)


def admin_required(f):
    """Exige que o perfil do usuário seja administrador."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if "usuario_id" not in session:
            return redirect("/login")
        if session.get("perfil", "").lower() not in ADMIN_PERFIS:
            flash("Acesso restrito a administradores.", "erro")
            return redirect("/")
        return f(*args, **kwargs)
    return decorated


def aluno_login_required(f):
    """Exige sessão de aluno ativa."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if "aluno_id" not in session:
            return redirect("/aluno/login")
        # Garante que não é uma sessão admin infiltrada
        if session.get("perfil") not in ("aluno", None):
            return redirect("/aluno/login")
        return f(*args, **kwargs)
    return decorated
