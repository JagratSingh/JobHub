"""Skill dictionary and extraction. No model: aliases matched on word boundaries."""
import re
from collections.abc import Iterator

# "Canonical|alias|alias". The canonical name is always an alias of itself.
_PLAIN = """
Python|python3
JavaScript|java script|ecmascript|es6
TypeScript|type script
Java
C++|cpp
C#|csharp|c sharp
.NET|dotnet|asp.net|.net core
PHP
Ruby
Rust
Kotlin
Scala
Perl
Dart
Elixir
Haskell
Lua
MATLAB
Bash|shell scripting|shell script
PowerShell
SQL
NoSQL
Solidity
Objective-C
Groovy
Node.js|nodejs|node js|node
NestJS|nest.js|nest js
Django
Django REST Framework|drf|djangorestframework
Flask
FastAPI|fast api
Celery
MikroORM|mikro-orm|mikro orm
TypeORM
Prisma
Sequelize
SQLAlchemy
Spring Boot|springboot
Spring|spring framework
Hibernate
Ruby on Rails|rails
Laravel
Symfony
Koa
Fastify
GraphQL
gRPC
REST APIs|rest api|restful|rest
WebSockets|websocket|socket.io
Microservices|microservice
Angular|angularjs|angular.js
React|react.js|reactjs
React Native
Next.js|nextjs
Vue|vue.js|vuejs
Nuxt|nuxt.js
Svelte|sveltekit
Redux
RxJS
NgRx
jQuery
HTML|html5
CSS|css3
Sass|scss
Tailwind CSS|tailwind|tailwindcss
Bootstrap
Material UI|mui|angular material
Webpack
Vite
Flutter
Android
iOS
SwiftUI
Electron
PostgreSQL|postgres|postgresql
MySQL
MariaDB
SQLite
MongoDB|mongo
Redis
Elasticsearch|elastic search|opensearch
Cassandra
DynamoDB
Oracle|oracle db|pl/sql
SQL Server|mssql|ms sql
Snowflake
BigQuery
Redshift
ClickHouse
Neo4j
Firebase|firestore
Supabase
Kafka|apache kafka
RabbitMQ
SQS
Airflow|apache airflow
dbt
Hadoop
Hive
Databricks
Azure Data Factory|adf
Azure Blob Storage|blob storage
Azure|microsoft azure
Azure DevOps
AWS|amazon web services
AWS Bedrock|bedrock
AWS Lambda|lambda functions
S3
EC2
ECS
EKS
CloudFormation
GCP|google cloud|google cloud platform
Docker|dockerfile|containerization|containerized
Kubernetes|k8s
Helm
Terraform
Ansible
Jenkins
GitHub Actions
GitLab CI|gitlab
CircleCI
CI/CD|ci cd|continuous integration|continuous delivery
Linux|unix
Nginx
Apache Superset|superset
Tableau
Power BI|powerbi
Looker
Grafana
Prometheus
Datadog
Sentry
ELK|logstash|kibana
ETL|elt|data pipelines|data pipeline
Data Warehousing|data warehouse
Data Modeling|data modelling
Pandas
NumPy
SciPy
scikit-learn|sklearn|scikit learn
TensorFlow
PyTorch
Keras
XGBoost
OpenCV
NLP|natural language processing
Computer Vision
Machine Learning|ml
Deep Learning
MLOps
LLMs|llm|large language models|large language model
Generative AI|genai|gen ai
Multimodal AI|multimodal
OpenAI API|openai|gpt-4|gpt
Whisper
Gemini
Ollama
Claude|anthropic
Hugging Face|huggingface|transformers
LangChain
LangGraph
LlamaIndex
RAG|retrieval augmented generation|retrieval-augmented generation
Vector Databases|vector database|pinecone|pgvector|chromadb|weaviate|faiss
Prompt Engineering
AI Agents|agentic|ai agent
Fine-tuning|fine tuning|finetuning
JWT|json web token|json web tokens
OAuth|oauth2|oauth 2.0
RBAC|role-based access control|role based access control
SSO|saml
OpenID Connect|oidc
Swagger|openapi|open api
Postman
Git
GitHub
Bitbucket
Jira
Confluence
Agile|scrum|kanban
TDD|test driven development|test-driven development
Unit Testing|unit tests
Jest
Mocha
Jasmine
Karma
Cypress
Playwright
Selenium
Pytest
JUnit
Twilio
Stripe API
SendGrid
Blockchain
Ethereum
Web3|web3.js|ethers.js
Smart Contracts|smart contract
Remix IDE|remix
Hardhat
System Design
Distributed Systems
Design Patterns
Data Structures|dsa
Algorithms
OOP|object oriented programming|object-oriented programming|object oriented
Multithreading|concurrency
Caching
Message Queues|message queue|job queues|job queue
Serverless
Event-Driven Architecture|event driven
API Design|api development
Performance Optimization|performance tuning
Observability|structured logging
Web Scraping|scrapy|beautifulsoup
Asyncio|async/await
Pydantic
Streamlit
Gradio
Unity
Unreal Engine
Figma
SEO
Salesforce
SAP
ServiceNow
Shopify
WordPress
Magento
Power Automate
SharePoint
Kotlin Multiplatform
Xamarin
Ionic
Three.js
D3.js|d3
WebRTC
PWA|progressive web app
Storybook
Micro Frontends|micro frontend|microfrontend
Accessibility|a11y|wcag
Networking|tcp/ip
Security|owasp|application security
Encryption|cryptography
Penetration Testing|pentesting
DevOps
SRE|site reliability
Cloud Computing|cloud native
Embedded Systems|embedded
RTOS
Verilog
VHDL
IoT
Robotics|ros
"""

# Ambiguous names: (canonical, pattern, flags). Case matters for most of these.
_STRICT = [
    ("R", r"\bR\b(?=\s*(?:,|/|programming|language|studio|shiny|\)|and\s+Python))|\bRStudio\b|\bR\s+programming\b", 0),
    ("Go", r"\b(?i:golang)\b|\bGo\b(?=\s*(?:,|/|\)|lang\b|programming|developer|engineer|\(|and\s+[A-Z]))", 0),
    ("Excel", r"\b(?:MS|Microsoft)\s+Excel\b|\bExcel\b(?=\s*(?:,|/|\)|spreadsheets?|macros|VBA|sheets))", 0),
    ("Express", r"\bexpress\.?js\b|\bExpress\b(?=\s*(?:,|/|\)|framework|server|middleware))", 0),
    ("Spark", r"\b(?:apache\s+spark|pyspark|spark\s+sql|spark\s+streaming)\b|\bSpark\b(?=\s*(?:,|/|\)|jobs|clusters?))", re.I),
    ("Swift", r"\bSwift\b(?=\s*(?:,|/|\)|\.(?:\s|$)|\d|programming|developer|and\s+[A-Z]|or\s+[A-Z]))", 0),
    ("Bull", r"\bbull\s*mq\b|\bBull\b(?=\s*(?:,|/|\)|queues?|$))", re.M),
    ("C", r"\bC\b(?=\s*(?:,\s*C\+\+|/\s*C\+\+|programming|language\b))", 0),
    ("Rails", r"\bRuby\s+on\s+Rails\b", re.I),
    ("Unity", r"\bUnity\s*(?:3D|engine)\b", re.I),
]
_STRICT_ONLY = {"Unity"}  # dictionary names that are too ambiguous to match plainly

_ALIAS: dict[str, str] = {}
for _line in _PLAIN.strip().splitlines():
    _names = [n.strip() for n in _line.split("|") if n.strip()]
    if _names[0] in _STRICT_ONLY:
        continue
    for _n in _names:
        _ALIAS.setdefault(_n.lower(), _names[0])
_ALIAS.pop("rails", None)

ALL_SKILLS = sorted({*_ALIAS.values(), *(s[0] for s in _STRICT if s[0] != "Rails")}, key=str.lower)

# Longest alias first so "django rest framework" wins over "django".
_alts = "|".join(re.escape(a).replace(r"\ ", r"[\s-]+") for a in sorted(_ALIAS, key=len, reverse=True))
_COMBINED = re.compile(rf"(?<![A-Za-z0-9+#])(?:{_alts})(?![A-Za-z0-9+#]|\.[A-Za-z])", re.I)
_STRICT_RE = [(name, re.compile(pat, flags)) for name, pat, flags in _STRICT]
_WORD = re.compile(r"[A-Za-z0-9+#.]+")

# "Spring" is also a season, a town (Silver Spring) and a benefits company (Spring Health). In real
# job ads it is the framework about 98 times in 100, so it counts unless the words beside it say no.
_SEASON = r"(?:winter|summer|fall|autumn)"
_NOT_SPRING_BEFORE = re.compile(
    rf"\b(?:silver[ \t]+|{_SEASON}(?:[ \t]+20[23]\d)?[ \t,/&–-]*(?:\b(?:and|or|to)[ \t]+)?)$", re.I)
_NOT_SPRING_AFTER = re.compile(
    rf"[ \t,/&–-]*(?:\b(?:and|or|to|of)[ \t]+)?(?:{_SEASON}|20[23]\d)\b"
    r"|[ \t]+(?:health|semester|term|quarter|season|break|intern(?:ship)?s?|co-?ops?|into[ \t]+action)\b", re.I)
# Written small it is more often the season, so it needs a telling word or another skill beside it.
_SEASON_TALK = re.compile(r"\b(?:this|next|last|late|early|every)[ \t]+$", re.I)
_SPRING_WORK = re.compile(r"[\s-]+(?:mvc|security|data|cloud|batch|webflux|core|jpa|jdbc|aop|ecosystem|frameworks?"
                          r"|developers?|engineers?)\b", re.I)
_LIST_SIGNS = re.compile(r"(?:[\s,/&+|()•·*]|\b(?:and|or|with|using)\b)*", re.I)


def _is_framework(text: str, m: re.Match, last: int | None) -> bool:
    """Whether this "spring" is the Java framework. `last` is where the skill before it ended."""
    start, end = m.span()
    near = max(0, start - 30)
    if _NOT_SPRING_BEFORE.search(text, near, start) or _NOT_SPRING_AFTER.match(text, end):
        return False
    if m.group(0) != "spring":
        return True
    if _SEASON_TALK.search(text, near, start):
        return False
    return bool(_SPRING_WORK.match(text, end)
                or _COMBINED.match(text, _LIST_SIGNS.match(text, end).end())
                or (last is not None and _LIST_SIGNS.fullmatch(text, last, start)))


def _named(text: str) -> Iterator[tuple[str, str]]:
    """Each plain dictionary name in the text, in order: (alias as found, canonical name)."""
    last = None
    for m in _COMBINED.finditer(text):
        alias = re.sub(r"[\s-]+", " ", m.group(0).lower())
        name = _ALIAS.get(alias) or _ALIAS.get(alias.replace(" ", "-"))
        if not name or (alias == "spring" and not _is_framework(text, m, last)):
            continue
        last = m.end()
        yield alias, name


def extract_skills(text: str) -> list[str]:
    """Canonical skill names found in the text, in dictionary order."""
    found: set[str] = set()
    for alias, name in _named(text or ""):
        found.add(name)
        if " " in alias:  # "azure data factory" also means Azure
            for word in _WORD.findall(alias):
                if word in _ALIAS and len(word) > 2:
                    found.add(_ALIAS[word])
    for name, pattern in _STRICT_RE:
        if pattern.search(text or ""):
            found.add("Ruby on Rails" if name == "Rails" else name)
    return sorted(found, key=str.lower)


# Working with the left skill means working with the right ones: a NestJS service is Node.js
# and TypeScript work. Applied to my resume only, never to a job's list (that would inflate it).
IMPLIES: dict[str, tuple[str, ...]] = {
    "NestJS": ("Node.js", "TypeScript"),
    "Express": ("Node.js",),
    "Bull": ("Node.js",),
    "MikroORM": ("Node.js", "TypeScript"),
    "TypeORM": ("Node.js", "TypeScript"),
    "Prisma": ("Node.js",),
    "Sequelize": ("Node.js",),
    "Next.js": ("React", "JavaScript"),
    "React": ("JavaScript",),
    "Vue": ("JavaScript",),
    "Angular": ("TypeScript",),
    "Django REST Framework": ("Django", "Python", "REST APIs"),
    "Django": ("Python",),
    "Flask": ("Python",),
    "FastAPI": ("Python",),
    "Celery": ("Python",),
    "SQLAlchemy": ("Python",),
    "Pydantic": ("Python",),
    "Spring Boot": ("Spring", "Java"),
    "Spring": ("Java",),
    "Ruby on Rails": ("Ruby",),
    "Laravel": ("PHP",),
}


def implied(skills: list[str]) -> list[str]:
    """Skills my listed ones imply that I did not list myself ('NestJS' gives 'Node.js')."""
    have = {s.lower() for s in skills}
    out: list[str] = []
    queue = list(skills)
    while queue:
        for extra in IMPLIES.get(queue.pop(0), ()):
            if extra.lower() not in have:
                have.add(extra.lower())
                out.append(extra)
                queue.append(extra)
    return out


def mentions(text: str, names: list[str]) -> dict[str, int]:
    """How often each of these skills is named in the text, by any alias. Ranks a job's asks."""
    want = {n.lower(): n for n in names}
    counts = {n: 0 for n in names}
    for _, name in _named(text or ""):
        if name.lower() in want:
            counts[want[name.lower()]] += 1
    for name, pattern in _STRICT_RE:
        name = "Ruby on Rails" if name == "Rails" else name
        if name.lower() in want:
            counts[want[name.lower()]] += len(pattern.findall(text or ""))
    return counts


def canonical(name: str) -> str:
    """Map user-typed skill to its dictionary name when known, else keep as typed."""
    name = " ".join(name.split())
    return _ALIAS.get(name.lower(), name)
