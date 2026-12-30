"""Interview questions to practise, by skill, for a prep sheet.

Pitched at a developer with a few years of experience: what interviewers for backend and full
stack roles in India commonly ask. Keys are canonical names from skills.py.
"""
import re


BY_SKILL: dict[str, list[str]] = {
    "Python": [
        "What is the difference between a list, a tuple and a set, and when would you use each?",
        "How do generators work, and when do they save memory?",
        "Explain the GIL. When do threads help in Python, and when do you need processes or asyncio?",
        "What do decorators do? Write one that times a function.",
    ],
    "Asyncio": [
        "What happens when you await a coroutine? How does the event loop schedule work?",
        "How would you run ten HTTP calls at once and stop if one fails?",
        "What goes wrong if you call blocking code inside an async function, and how do you fix it?",
    ],
    "FastAPI": [
        "How does dependency injection work in FastAPI, and what do you use it for?",
        "When should a FastAPI route be async def and when plain def?",
        "How do Pydantic models validate requests and shape responses?",
        "How would you add authentication and rate limiting to a FastAPI service?",
    ],
    "Django": [
        "Walk through what happens from an HTTP request to a Django response.",
        "What is the N+1 query problem in the Django ORM? How do select_related and prefetch_related help?",
        "How do Django migrations work, and how do you change a column on a large table safely?",
        "How do you write custom middleware, and when would you need one?",
    ],
    "Django REST Framework": [
        "When do you use a ModelSerializer, and when a plain Serializer?",
        "How do viewsets and routers differ from APIViews?",
        "How would you add pagination, filtering and per-object permissions to an endpoint?",
    ],
    "Flask": [
        "How do blueprints organise a Flask app?",
        "What are the application context and the request context?",
        "How would you structure configuration for development, testing and production?",
    ],
    "Celery": [
        "How do Celery workers, the broker and the result backend fit together?",
        "How do you make a task safe to retry (idempotent)? What happens when a worker dies mid-task?",
        "How would you schedule periodic jobs and watch for stuck tasks?",
    ],
    "Pydantic": [
        "How do you write a custom validator, and what is the difference between field and model validators?",
        "How do you keep API models separate from database models?",
    ],
    "SQLAlchemy": [
        "What is the difference between the Core and the ORM?",
        "How do sessions and transactions work, and where do you open and close them in a web app?",
    ],
    "Node.js": [
        "Explain the Node.js event loop. What blocks it, and how do you find out?",
        "process.nextTick, setImmediate and promises: in which order do they run?",
        "How do streams work, and when would you use one instead of reading a whole file?",
        "How do you handle errors in async code so the process does not crash?",
    ],
    "NestJS": [
        "How do modules, providers and dependency injection work in NestJS?",
        "What are guards, interceptors, pipes and filters, and in what order do they run?",
        "How would you validate request bodies with DTOs and class-validator?",
        "How did you structure background jobs (for example with Bull) in a NestJS app?",
    ],
    "Express": [
        "How does middleware work in Express, and how do you write error-handling middleware?",
        "How would you structure routes, controllers and services in a larger Express app?",
    ],
    "Bull": [
        "How do Bull queues use Redis? What happens to a job if the worker crashes?",
        "How do you set retries, backoff and concurrency for a queue?",
    ],
    "TypeScript": [
        "What is the difference between an interface and a type alias?",
        "Explain generics with an example from your code.",
        "What do unknown, any and never mean, and when do you use each?",
        "What are utility types like Partial, Pick and Record for?",
    ],
    "JavaScript": [
        "Explain closures with a practical example.",
        "What is the difference between == and ===, and between let, const and var?",
        "How does this work in regular functions compared with arrow functions?",
        "How do promises and async/await relate? How would you run tasks in parallel?",
    ],
    "Angular": [
        "How does change detection work, and what does OnPush change?",
        "What are signals, and how do they compare with RxJS observables?",
        "How do you share state between components (services, inputs and outputs, a store)?",
        "How do lazy-loaded routes and standalone components work?",
    ],
    "RxJS": [
        "switchMap, mergeMap, concatMap and exhaustMap: when do you use each?",
        "How do you avoid memory leaks from subscriptions?",
        "Subject, BehaviorSubject and ReplaySubject: what is the difference?",
    ],
    "React": [
        "How do useEffect dependencies work, and what are common mistakes?",
        "How do you stop needless re-renders (memo, useMemo, useCallback)?",
        "Where would you keep server data and where local UI state?",
    ],
    "Next.js": [
        "What is the difference between server and client components?",
        "When do you render on the server, statically or on the client?",
    ],
    "Vue": [
        "How does Vue's reactivity system track changes?",
        "Options API compared with the Composition API: what changes?",
    ],
    "HTML": [
        "What makes a page accessible? Name things you check.",
        "What are semantic elements, and why do they matter?",
    ],
    "CSS": [
        "Flexbox compared with grid: when do you use which?",
        "How does specificity work, and how do you keep styles from leaking?",
        "How do you build a layout that works on phones and desktops?",
    ],
    "SQL": [
        "Write a query for the second-highest salary in each department.",
        "Explain the kinds of JOIN with an example.",
        "WHERE compared with HAVING, and GROUP BY with window functions: what is the difference?",
        "How do indexes speed up reads, and what do they cost on writes?",
    ],
    "PostgreSQL": [
        "How would you find and fix a slow query? Walk through EXPLAIN ANALYZE.",
        "Which index types does PostgreSQL have (B-tree, GIN and so on), and when is each right?",
        "What are transaction isolation levels, and what problems does each prevent?",
        "When would you use JSONB columns, and what are the trade-offs?",
    ],
    "MySQL": [
        "How do InnoDB indexes work (clustered and secondary)?",
        "How would you investigate a deadlock?",
    ],
    "MongoDB": [
        "When is a document database a better fit than a relational one?",
        "Embedding compared with referencing: how do you decide?",
        "How do indexes and the aggregation pipeline work?",
    ],
    "Redis": [
        "What would you use Redis for, besides a cache?",
        "How do you choose expiry times, and how do you avoid a cache stampede?",
        "What happens to data when Redis restarts (RDB and AOF)?",
    ],
    "Caching": [
        "Cache-aside, write-through and write-behind: what are the trade-offs?",
        "How do you invalidate a cache when the data changes?",
    ],
    "Message Queues": [
        "Why put a queue between two services? What new problems does it bring?",
        "At-least-once compared with exactly-once delivery: how do you handle duplicates?",
    ],
    "Kafka": [
        "How do topics, partitions and consumer groups work?",
        "How is message order kept, and when is it not?",
    ],
    "RabbitMQ": [
        "Exchanges, queues and bindings: how does a message get routed?",
        "How do acknowledgements and dead-letter queues work?",
    ],
    "REST APIs": [
        "How do you design the endpoints for a resource, including errors and status codes?",
        "How do you version an API without breaking clients?",
        "PUT compared with PATCH, and what does idempotent mean?",
        "How would you paginate a large list?",
    ],
    "API Design": [
        "How do you design an API others will build on? What do you write down?",
        "How do you handle errors, retries and timeouts between services?",
    ],
    "GraphQL": [
        "When is GraphQL a better fit than REST, and when not?",
        "What is the N+1 problem in GraphQL resolvers, and how does DataLoader help?",
    ],
    "WebSockets": [
        "When would you use WebSockets instead of polling or server-sent events?",
        "How do you scale WebSocket connections across several servers?",
    ],
    "JWT": [
        "What is inside a JWT, and how is it verified?",
        "How do access and refresh tokens work together? How do you log someone out?",
        "Where should a browser keep tokens, and what are the risks of each place?",
    ],
    "OAuth": [
        "Walk through the authorization code flow with PKCE.",
        "What is the difference between authentication and authorization?",
    ],
    "Microservices": [
        "When would you split a service, and when keep a monolith?",
        "How do services talk to each other, and how do you handle one being down?",
        "How do you keep data consistent across services (sagas, outbox)?",
    ],
    "System Design": [
        "Design a URL shortener: API, data model, scaling reads.",
        "Design a rate limiter for an API.",
        "Design a notification service that sends email, SMS and push.",
    ],
    "Design Patterns": [
        "Which design patterns have you used, and why there?",
        "Explain dependency injection and why it helps testing.",
    ],
    "Docker": [
        "What is the difference between an image and a container?",
        "How do you keep images small and builds fast (layers, multi-stage builds)?",
        "How do containers talk to each other, and how do volumes keep data?",
    ],
    "Kubernetes": [
        "What do pods, deployments and services do?",
        "How do liveness and readiness probes differ?",
        "How would you roll out a new version without downtime?",
    ],
    "CI/CD": [
        "What runs in your pipeline from commit to production?",
        "How do you keep secrets out of the repository and the logs?",
    ],
    "GitLab CI": [
        "How are stages, jobs and runners organised in .gitlab-ci.yml?",
        "How do you cache dependencies and run tests in parallel?",
    ],
    "Git": [
        "Merge compared with rebase: when do you use each?",
        "How would you undo a bad commit that is already pushed?",
    ],
    "Linux": [
        "How do you find what is using the CPU or memory on a server?",
        "How do you read logs and follow one in real time?",
    ],
    "AWS": [
        "Which AWS services have you used, and for what?",
        "How do you give a service access to S3 without putting keys in code (IAM roles)?",
        "EC2, Lambda and containers: how do you choose?",
    ],
    "AWS Lambda": [
        "What is a cold start, and how do you reduce it?",
        "When is Lambda the wrong choice?",
    ],
    "Azure": [
        "Which Azure services have you used, and how were they connected?",
        "How do you handle secrets on Azure (Key Vault, managed identity)?",
    ],
    "Azure Data Factory": [
        "How did you build and schedule pipelines? How did you handle failures and reruns?",
        "How do you copy large data sets efficiently, with pagination and incremental loads?",
    ],
    "ETL": [
        "How do you make an ETL job safe to rerun?",
        "How do you check data quality between source and target?",
    ],
    "Unit Testing": [
        "What makes a good unit test? What do you mock and what not?",
        "How do you test code that calls another service or a database?",
    ],
    "Pytest": [
        "How do fixtures work, and how do you share them across tests?",
        "How do you test async code and HTTP calls with pytest?",
    ],
    "Jest": [
        "How do you mock modules and timers in Jest?",
        "How do you test a component that fetches data?",
    ],
    "LLMs": [
        "How would you make an LLM feature reliable in production (timeouts, retries, fallbacks)?",
        "How do you keep LLM cost and latency down?",
        "How do you test or evaluate the quality of LLM output?",
        "What is tool calling (function calling), and how did you use it?",
    ],
    "OpenAI API": [
        "How do you stream responses to the user, and why?",
        "How do you handle rate limits and errors from the API?",
    ],
    "RAG": [
        "Walk through a retrieval-augmented generation pipeline: chunking, embeddings, retrieval.",
        "How do you tell whether bad answers come from retrieval or from the model?",
    ],
    "Vector Databases": [
        "How does similarity search work, and what is an approximate index?",
    ],
    "Observability": [
        "Logs, metrics and traces: what does each tell you?",
        "How would you find out why one endpoint got slow last night?",
    ],
    "Java": [
        "How do equals and hashCode work together?",
        "Explain the JVM memory areas and garbage collection at a high level.",
    ],
    "Spring Boot": [
        "How does Spring's dependency injection work?",
        "How do you handle transactions with @Transactional, and what are its pitfalls?",
    ],
    "Go": [
        "How do goroutines and channels work? How do you avoid leaks?",
        "How does error handling in Go differ from exceptions?",
    ],
}

BEHAVIORAL = [
    "Tell me about yourself (2 minutes: now, before, why this role).",
    "Tell me about a project you are proud of. What was your part, and what changed because of it?",
    "Tell me about a bug or outage you fixed under pressure.",
    "Tell me about a time you disagreed with a teammate or lead. What happened?",
    "Tell me about a time you had to learn something new quickly.",
    "What would you do differently on your last project?",
    "Why are you looking to move now?",
]

ASK_THEM = [
    "What would success look like for this role in the first three months?",
    "What does a normal week look like for the team?",
    "How does code get from a pull request to production here?",
    "What is the biggest technical challenge the team is working on?",
    "How is feedback given, and how do people grow here?",
    "What are the next steps after this round?",
]

# What each kind of round usually checks, keyed by words in the round's name.
ROUND_TIPS: list[tuple[tuple[str, ...], str]] = [
    (("hr", "screen", "recruiter", "intro"),
     "Have your notice period, current and expected pay, and a 2-minute introduction ready. "
     "Ask about the team, the rounds ahead and the timeline."),
    (("design", "architecture", "lld", "hld"),
     "Clarify requirements and scale first, then sketch the API and data model, then grow it. "
     "Say the trade-offs out loud."),
    (("dsa", "coding", "machine", "online", "test", "assessment"),
     "Talk through your approach before coding, start simple, then improve. Test with an edge case "
     "before you say done."),
    (("assignment", "take-home", "take home"),
     "Read the brief twice, ask questions early, keep a short README with how to run it and the trade-offs you made."),
    (("manager", "hiring manager", "culture", "final", "director", "cto"),
     "Prepare two project stories with your part, the result and what you learned. Ask how the team works."),
    (("technical", "tech", "round", "interview"),
     "Expect questions on your projects and the main skills of the role. Know your resume lines in depth."),
]


def round_tip(name: str) -> str:
    """The tip for a round's kind. Words match at a word start: "HR round" yes, "Round three" no."""
    low = (name or "").lower()
    for words, tip in ROUND_TIPS:
        if any(re.search(r"(?<![a-z0-9])" + re.escape(w), low) for w in words):
            return tip
    return ""


def questions_for(skills: list[str], limit: int = 18, per_skill: int = 3) -> list[dict[str, object]]:
    """Practice questions for the job's skills, in the order given, at most `limit` in all."""
    out, total = [], 0
    for skill in skills:
        qs = BY_SKILL.get(skill, [])[:per_skill]
        if not qs:
            continue
        qs = qs[:max(0, limit - total)]
        if not qs:
            break
        out.append({"skill": skill, "questions": qs})
        total += len(qs)
    return out
