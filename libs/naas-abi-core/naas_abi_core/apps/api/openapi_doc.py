TAGS_METADATA = [
    {
        "name": "Overview",
        "description": """
### Project Overview
The **ABI** (Artificial Business Intelligence) project is a Python-based backend framework designed to serve as the core infrastructure for building an Organizational AI System. 
This system empowers businesses to integrate, manage, and scale AI-driven operations with a focus on ontology, assistant-driven workflows, and analytics.\n
Designed for flexibility and scalability, ABI provides a customizable framework suitable for organizations aiming to create intelligent, automated systems tailored to their needs.

### API Overview
The engine API serves health and readiness probes, module routes and module apps (`/app-html/`).
It serves no routes that run agents, pipelines, workflows or tools: call them through Nexus, where IAM decides each call.
        """,
    },
    {
        "name": "Authentication",
        "description": """
The engine has no shared key. Each caller uses its own credential:

- Agents: Nexus `/api/v1/chat/completions` with a personal key (`abi_pk_`, Nexus, Account, API keys).
- Workflows and pipelines: Nexus `/api/workflows` or `/api/workspaces/{id}/workflows` with a personal key.
- Module apps (`/app-html/`): an app link (`abi_gk_`, from Nexus `POST /api/apps/access-token`),
  as `Authorization: Bearer <link>` or `?token=<link>`, on each request: no cookie carries it.
- Module routes: the module checks its callers itself; the engine guard takes no shared key.

*Example: an agent through Nexus*

```python
import requests

url = "https://<your-nexus>/api/v1/chat/completions"
headers = {"Authorization": f"Bearer {personal_key}"}
body = {"model": "<agent>", "messages": [{"role": "user", "content": "Hello"}]}

response = requests.post(url, headers=headers, json=body)
print(response.json())
```
        """,
    },
]

# The landing's link to the docs, shown only when the API serves them (api_docs_enabled).
API_LANDING_DOCS_LINK = """        <div class="buttons">
            <a href="/redoc">Go to Documentation</a>
        </div>"""

API_LANDING_HTML = """
<!DOCTYPE html>
<html>
    <head>
        <title>[TITLE]</title>
        <link rel="icon" type="image/x-icon" href="[FAVICON_URL]">
        <style>
            body {
                font-family: Arial, sans-serif;
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                height: 100vh;
                margin: 0;
                background-color: #000000;
                color: white;
            }
            .logo {
                width: 200px;
                margin-bottom: 20px;
            }
            h1 {
                font-size: 48px;
                margin-bottom: 40px;
            }
            .buttons {
                display: flex;
                gap: 20px;
            }
            a {
                padding: 12px 24px;
                font-size: 18px;
                border: none;
                border-radius: 4px;
                cursor: pointer;
                text-decoration: none;
                color: white;
                background-color: #007bff;
                transition: background-color 0.2s;
            }
            a:hover {
                background-color: #0056b3;
            }
        </style>
    </head>
    <body>
        <img src="[LOGO_URL]" alt="Logo" class="logo">
        <h1>Welcome to [TITLE]!</h1>
        <p>[DESCRIPTION]</p>
[DOCS_LINK]
    </body>
</html>
"""
