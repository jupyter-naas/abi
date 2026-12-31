"""Slides, documents and sheets: ``project/<kind>/<slug>``.

The feature is the project's kind (``slides``, ``documents``, ``sheets``), so
callers pass it to ``authz`` (or ``project_guard``) themselves. Reading a
project is everything that leaves it as it is: its content, history, a diff, a
download, an asset. Every other call changes a repository, writes into the
workspace drive (a deck's exports, #2208), and needs ``write``.
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype

_DEPRECATED = "Deprecated: authorizes nothing (an office project has no runtime)."

TYPES = (rtype("project", id="path"),)

ACTIONS = (
    action("ListProjects", "list", "project"),
    action("ListProjectTemplates", "list", "project"),
    action("GetProject", "read", "project"),
    action("CreateProject", "write", "project"),
    # Rename, archive.
    action("UpdateProject", "write", "project"),
    # Replace the content (PUT).
    action("SaveProject", "write", "project"),
    action("ApplyProjectTemplate", "write", "project"),
    # Copy a project as saved onto its repository's default branch (Slides).
    action("PublishProject", "write", "project"),
    # Slides, sections, tabs and document commands: inserted, deleted,
    # duplicated, reordered, edited.
    action("EditProject", "write", "project"),
    # An export made on the server and kept in the workspace drive (slides, #2208).
    action("ExportProject", "write", "project"),
    # Deprecated (catalog 32): the runtime routes are removed (#2351). Kept declared for
    # the policies that may name it; no route asks for it.
    action("EnsureProjectRuntime", "write", "project", description=_DEPRECATED),
    # A workbook draft calculated on the server, never saved.
    action("EvaluateProject", "write", "project"),
)
