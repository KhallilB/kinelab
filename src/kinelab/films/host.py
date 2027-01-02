"""Bind a film session to the operator and approved project."""

from ..film_session import FilmSession, require
from ..projects import ProjectSession, resolve_project


class FilmHost:
    """Keep one host per operator connection across project switches."""

    def __init__(self, registry, *, operator: str):
        self._projects = ProjectSession(registry, operator=operator)

    def switch(self, project) -> FilmSession:
        return _open(self._projects, project, share_pause=False)


def project_session(registry, project) -> FilmSession:
    approved = resolve_project(registry, {"project": project, "capability": "motion"})
    require(approved.operator)
    return _open(
        ProjectSession(registry, operator=approved.operator), project, share_pause=True
    )


def _open(projects, project, *, share_pause):
    from ..films.review import Film

    approved = projects.switch({"project": project, "capability": "motion"})
    require(approved.operator and approved.plays)

    def resolve(key):
        require(key in approved.plays)
        path = projects.current(approved).root / f"{key}.json"
        require(not path.is_symlink())
        return Film.model_validate_json(path.read_bytes())

    def movie(film):
        require(resolve(film.play_id).review_ref == film.review_ref)
        path = approved.root / f"{film.play_id}.mp4"
        require(not path.is_symlink())
        return path.read_bytes()

    return FilmSession(
        resolve,
        approved.plays,
        approved.root / ".film",
        movie,
        project=project,
        operator=approved.operator,
        feedback=approved.feedback_allowed,
        share_pause=share_pause,
    )
