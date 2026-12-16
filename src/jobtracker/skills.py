"""Spot the skills a text mentions, from a fixed list, so a posting can be compared with a resume.

A plain word list rather than a model: the result is easy to explain ("the posting says Kubernetes,
your resume doesn't") and the same every time. It only knows software and data skills; add to SKILLS
as you meet postings that ask for something else.
"""

from __future__ import annotations

import re

# name shown -> other spellings. Matching ignores case and needs word boundaries.
SKILLS: dict[str, tuple[str, ...]] = {
    # languages
    "Python": (), "Java": (), "JavaScript": ("js",), "TypeScript": (), "C++": ("cpp",), "C#": ("csharp",),
    "Rust": (), "Kotlin": (), "Swift": (), "Scala": (), "Ruby": (), "PHP": (), "MATLAB": (), "Bash": ("shell scripting",),
    "SQL": (), "HTML": (), "CSS": (),
    # web and apps
    "React": ("react.js", "reactjs"), "Angular": (), "Vue": ("vue.js",), "Next.js": ("nextjs",), "Node.js": ("nodejs",),
    "Express.js": ("expressjs",), "Django": (), "Flask": (), "FastAPI": (), "Spring": ("spring boot", "spring framework", "spring mvc", "springboot"), ".NET": ("dotnet",),
    "GraphQL": (), "REST": ("rest api", "rest apis"), "gRPC": (), "Tailwind": (),
    # data
    "PostgreSQL": ("postgres",), "MySQL": (), "SQLite": (), "MongoDB": ("mongo",), "Redis": (), "Elasticsearch": (),
    "Snowflake": (), "BigQuery": (), "Redshift": (), "Databricks": (), "Spark": ("pyspark", "apache spark"), "Hadoop": (),
    "Kafka": (), "Airflow": (), "dbt": (), "ETL": ("elt",), "Pandas": (), "NumPy": (), "Tableau": (), "Power BI": ("powerbi",),
    "Excel": (), "data modeling": ("data modelling",), "data warehouse": ("data warehousing",), "data pipelines": ("data pipeline",),
    # machine learning
    "machine learning": ("ml",), "deep learning": (), "PyTorch": (), "TensorFlow": (), "scikit-learn": ("sklearn",),
    "Keras": (), "NLP": ("natural language processing",), "computer vision": (), "LLM": ("llms", "large language model",
    "large language models"), "RAG": ("retrieval-augmented generation", "retrieval augmented generation"),
    "embeddings": ("vector search", "vector database"), "fine-tuning": ("fine tuning", "finetuning"),
    "reinforcement learning": (), "MLOps": (), "Hugging Face": ("huggingface",), "LangChain": (), "OpenCV": (),
    "statistics": ("statistical modeling",), "A/B testing": ("ab testing",), "time series": (),
    # cloud and operations
    "AWS": ("amazon web services",), "GCP": ("google cloud",), "Azure": (), "Docker": (), "Kubernetes": ("k8s",),
    "Terraform": (), "Ansible": (), "CI/CD": ("ci cd", "continuous integration"), "GitHub Actions": (), "Jenkins": (),
    "Linux": ("unix",), "Git": (), "microservices": (), "serverless": ("lambda",), "observability": (),
    "Prometheus": (), "Grafana": (),
    # practices
    "distributed systems": (), "system design": (), "data structures": (), "algorithms": (), "object-oriented": ("oop",),
    "unit testing": ("unit tests", "pytest", "junit"), "test automation": ("selenium", "playwright", "cypress"),
    "Agile": ("scrum",), "Jira": (), "code review": ("code reviews",), "API design": (),
    "cybersecurity": ("cyber security", "information security"), "TCP/IP": (), "embedded": ("firmware", "embedded systems", "embedded software", "embedded c"),
    "simulation": (), "security clearance": ("clearance",),
}
# These names are also ordinary words ("excel at", "react quickly", "the rest of", "Spring 2027"), so
# they only count when written exactly like this.
EXACT: dict[str, tuple[str, ...]] = {
    "Excel": ("Excel",), "Swift": ("Swift",), "Rust": ("Rust",), "Ruby": ("Ruby",), "React": ("React", "ReactJS"),
    "Spark": ("Spark",), "REST": ("REST", "RESTful"), "RAG": ("RAG",), "Spring": (), "Express.js": (), "Flask": ("Flask",),
    "Angular": ("Angular", "AngularJS"), "Git": ("Git", "git"), "ETL": ("ETL", "ELT"), "LLM": ("LLM", "LLMs"),
    "statistics": ("Statistics", "statistics"), "embedded": (),
}
# One-letter names and "Go" collide with ordinary text ("Go beyond", "R&D", "C-suite"), so they are
# only counted where they sit in a list: after a comma, slash, bracket, "and" or "or", or before a comma or slash.
SHORT = ("Go", "R", "C")

_EDGE_L, _EDGE_R = r"(?<![A-Za-z0-9+#.])", r"(?![A-Za-z0-9+#])"
_LISTED = r"(?:(?<=[,/(]\s)|(?<=[,/(])|(?<=\band\s)|(?<=\bor\s))"


def _alts(names: tuple[str, ...]) -> str:
    return "|".join(re.escape(n).replace(r"\ ", r"[\s-]+") for n in sorted(names, key=len, reverse=True))


def _patterns() -> list[tuple[str, re.Pattern[str]]]:
    out = []
    for name, alts in SKILLS.items():
        loose = alts if name in EXACT else (name, *alts)
        if loose:
            out.append((name, re.compile(f"{_EDGE_L}(?:{_alts(loose)}){_EDGE_R}", re.I)))
        if EXACT.get(name):
            out.append((name, re.compile(f"{_EDGE_L}(?:{_alts(EXACT[name])}){_EDGE_R}")))
    for name in SHORT:
        out.append((name, re.compile(rf"{_LISTED}{name}(?![A-Za-z0-9+#&-])|(?<![A-Za-z0-9+#.&-]){name}(?=\s*[,/])")))
    out.append(("Go", re.compile(r"\bgolang\b", re.I)))
    return out


_PATTERNS = _patterns()


def find(text: str) -> list[str]:
    """The skills `text` mentions, each once, in the order they first appear."""
    first: dict[str, int] = {}
    for name, pattern in _PATTERNS:
        m = pattern.search(text)
        if m and m.start() < first.get(name, len(text) + 1):
            first[name] = m.start()
    return sorted(first, key=first.get)
