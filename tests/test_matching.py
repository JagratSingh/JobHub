from datetime import date

from app import matching as m
from app import resume
from app.discover import parse_company_url
from app.skills import canonical, extract_skills, mentions

COMMON_SKILLS = [
    "Angular", "Apache Superset", "AWS Bedrock", "Azure", "Azure Blob Storage", "Azure Data Factory", "Bull",
    "C++", "Celery", "CSS", "Databricks", "Django", "Django REST Framework", "Docker", "ETL", "FastAPI", "Flask",
    "Gemini", "Git", "GraphQL", "HTML", "Java", "JavaScript", "JWT", "Kafka", "Kubernetes", "LLMs", "MikroORM",
    "MongoDB", "Multimodal AI", "NestJS", "Node.js", "Ollama", "OpenAI API", "PostgreSQL", "Postman", "Python",
    "RBAC", "React", "REST APIs", "Solidity", "SQL", "Swagger", "Terraform", "Twilio", "TypeScript", "Whisper",
]


def test_common_skills_are_recognised():
    """Written the way people write them: other names, brackets, slashes, "Azure Data Factory" meaning Azure too."""
    text = ("Whisper, TypeScript, Twilio, Terraform, Swagger/OpenAPI, SQL, Solidity, REST APIs, React, role-based access "
            "control, Python, Postman, PostgreSQL, OpenAI API, Ollama, Node.js, NestJS, multimodal AI, MongoDB, MikroORM, "
            "LLMs, Kubernetes, Kafka, JWT, JavaScript, Java, HTML, GraphQL, Git, Gemini, Flask, FastAPI, ETL, Docker, "
            "Django REST Framework, Django, Databricks, CSS, Celery, C++, message queues (Bull), Azure Data Factory, "
            "Azure Blob Storage, AWS Bedrock, Apache Superset, Angular")
    found = set(extract_skills(text))
    assert not [s for s in COMMON_SKILLS if s not in found]


def test_tricky_skill_names():
    found = extract_skills("Strong C++ and C# with .NET, plus node.js services")
    assert {"C++", "C#", ".NET", "Node.js"} <= set(found)


def test_no_false_positives_for_ambiguous_names():
    text = ("We go to market fast. Our R&D team will excel. You express ideas clearly, spark joy "
            "and deliver swift results. Go the extra mile.")
    assert not {"R", "Go", "Excel", "Express", "Spark", "Swift"} & set(extract_skills(text))


def test_ambiguous_names_match_in_real_context():
    found = set(extract_skills("Languages: Go, R, Swift. Tools: Express framework, Apache Spark, MS Excel"))
    assert {"Go", "R", "Swift", "Express", "Spark", "Excel"} <= found


def test_spring_the_framework_is_not_the_season():
    for text in ("Java, Spring, Hibernate", "Java and Spring", "SPRING / STRUTS", "Spring 5 with JPA",
                 "Fall in love with our stack: Spring Security, Spring Cloud", "a Spring based service",
                 "Winter project in Spring Boot", "core java, spring and hibernate", "apis using spring/springboot",
                 "ruby, spring We are hiring", "spring mvc", "java spring developer"):
        assert "Spring" in extract_skills(text), text
    for text in ("more hours in spring if you like", "We spring into action", "Spring into action with us",
                 "Internship, Spring 2027", "Winter 2026 - Spring 2027", "WINTER/SPRING/SUMMER 2026",
                 "our Fall, Spring, and Summer cohorts", "Spring internship", "in late spring 2026",
                 "obsolete by next spring. Learn Java", "Starting this spring, Java teams grow",
                 "e.g. spring planning, daily standups", "therapy through Spring Health", "Silver Spring, MD"):
        assert "Spring" not in extract_skills(text), text
    # the wrong ones do not add to a skill that is really asked for, and what I type is still known
    assert mentions("Spring Health. Java, Spring and Spring Cloud. Starts in Spring 2027.", ["Spring"]) == {"Spring": 2}
    assert canonical("spring") == "Spring"


def test_keyword_derivation():
    assert m.derive_keywords(["frontend developer"]) == ["frontend"]
    assert m.derive_keywords(["data analyst"]) == ["data analyst"]
    assert m.derive_keywords(["software engineer"]) == ["software engineer"]
    assert m.derive_keywords(["Node.js developer", "full stack engineer"]) == ["node", "fullstack"]


def test_title_matching():
    kw = ["fullstack", "backend", "software engineer", "node", "ai", "sde"]
    assert m.title_matches("Full-Stack Developer (Angular)", kw)
    assert m.title_matches("Senior Back End Engineer", kw)
    assert m.title_matches("Software Development Engineer II", kw)
    assert m.title_matches("Specialist, Software Development & Engineering", kw)
    assert m.title_matches("SDE-2, Payments", kw)
    assert m.title_matches("Node.js Developer", kw)
    assert m.title_matches("AI Engineer", kw)
    assert not m.title_matches("Software Sales Executive", kw)
    assert not m.title_matches("Maintenance Engineer", kw)   # "ai" must be a whole word
    assert not m.title_matches("Account Manager", kw)


def test_location_filter():
    want = ["India", "Remote"]
    assert m.location_matches("Pune, Maharashtra", False, want)
    assert m.location_matches("Bangalore", False, want)
    assert m.location_matches("New York", True, want)
    assert m.location_matches("Work from home", False, want)
    assert m.location_matches("", False, want)                 # unknown is kept
    assert not m.location_matches("Indianapolis, Indiana", False, want)
    assert not m.location_matches("Berlin", False, want)
    assert m.location_matches("Berlin", False, ["Anywhere"])
    assert m.location_matches("Berlin, Germany", False, ["Germany"])


def test_dedup_key():
    a = m.dedup_key("Acme Technologies Pvt. Ltd.", "Back-end Engineer", "Bangalore, India")
    b = m.dedup_key("ACME", "Backend Engineer", "Bengaluru")
    assert a == b
    assert m.dedup_key("Acme", "Backend Engineer", "Gurgaon") == m.dedup_key("Acme Inc", "Backend Engineer", "Gurugram, HR")
    assert a != m.dedup_key("Acme", "Backend Engineer", "Pune")
    assert a != m.dedup_key("Acme", "Frontend Engineer", "Bengaluru")


def test_score():
    skills, kw = ["Python", "Django", "PostgreSQL", "Docker", "Redis"], ["backend"]
    # coverage is matched / max(skills found, 5): three skills can no longer score 100
    three = m.score_job("Backend Engineer", "Python, Django, PostgreSQL. 2+ years of experience.", skills, kw, 2)
    assert three["score"] == 78 and three["missing"] == [] and three["fit"] == "good"
    good = m.score_job("Backend Engineer", "Python, Django, PostgreSQL, Docker, Redis. 2+ years of experience.",
                       skills, kw, 2)
    assert good["score"] == 100
    partial = m.score_job("Backend Engineer", "Python, Java, Kubernetes, Kafka. 6+ years experience", skills, kw, 2)
    assert partial["matched"] == ["Python"] and "Kafka" in partial["missing"]
    assert partial["fit"] == "over" and partial["score"] <= 35
    stretch = m.score_job("Backend Engineer", "Python, Django, PostgreSQL, Docker, Redis. 3+ years of experience.",
                          skills, kw, 2)
    assert stretch["fit"] == "stretch" and stretch["score"] == round((55 + 30 + 7.5) * 0.85, 1)
    unknown = m.score_job("Backend Engineer", "Python, Django, PostgreSQL, Docker, Redis", skills, kw, 2)
    assert unknown["fit"] == "unknown" and unknown["score"] == round(94 * 0.8, 1)  # short and no years stated
    long_text = "Python, Django, PostgreSQL, Docker, Redis. " + "We build reliable backend services. " * 12
    assert m.score_job("Backend Engineer", long_text, skills, kw, 2)["score"] == 94
    off = m.score_job("Chef", "Cooking", skills, kw, 2)
    assert off["score"] < 15


def test_two_plus_years_is_a_full_fit():
    d = m.derive({"title": "Backend Engineer", "description": "2+ years of experience"},
                 {"skills": [], "keywords": ["backend"], "years": 2.0, "max_over": 1.0}, breakdown=True)
    assert d["fit"] == "good" and d["breakdown"]["parts"]["experience"] == 15  # exp_fit 1.0
    d = m.derive({"title": "Backend Engineer", "description": "2-5 years of experience"},
                 {"skills": [], "keywords": ["backend"], "years": 2.0, "max_over": 1.0})
    assert d["fit"] == "good" and (d["exp_min"], d["exp_max"]) == (2, 5)


def test_fit_for_two_years():
    p = {"skills": [], "keywords": [], "years": 2.0, "max_over": 1.0}
    fit = lambda text: m.derive({"title": "Engineer", "description": text}, p)["fit"]
    assert fit("2 years of experience") == "good"
    assert fit("3 years of experience") == "stretch"
    assert fit("4 years of experience") == "over"
    assert m.derive({"title": "Engineer", "description": "4 years of experience"}, {**p, "max_over": 2})["fit"] == "stretch"


def test_model_building_penalty():
    p = {"skills": ["Python", "OpenAI API", "LLMs"], "keywords": ["backend"], "years": 2.0}
    plain = m.derive({"title": "Backend Engineer", "description": "Python services"}, p)
    ml = m.derive({"title": "Backend Engineer", "description": "Python services with PyTorch and TensorFlow"}, p)
    assert ml["score"] < plain["score"]
    llm = m.derive({"title": "Backend Engineer", "description": "Python services calling the OpenAI API"}, p)
    assert llm["score"] >= plain["score"]  # LLM integration is a plus, not a penalty


def test_exclude_keywords():
    ex = ["machine learning", "ml", "ai trainer", "data scientist"]
    assert m.excluded("Machine Learning Engineer", ex)
    assert m.excluded("ML Engineer", ex)
    assert m.excluded("AI Trainer - Marathi", ex)
    assert not m.excluded("HTML Developer", ex)
    assert not m.excluded("Backend Engineer, AI Platform", ex)
    assert not m.excluded("Full Stack Developer (GenAI)", ex)


def test_years_of_named_work_count_as_experience():
    assert m.required_years("3–5 years of backend development") == 3
    assert m.required_years("5+ years building production web applications") == 5
    assert m.required_years("Built on 10 years of engineering excellence") is None
    assert m.required_years("The founder spent 7 years building consumer brands") is None


def test_required_years():
    assert m.required_years("3-5 years of experience in Python") == 3
    assert m.required_years("Minimum 4+ yrs experience") == 4
    assert m.required_years("No numbers here") is None
    assert m.required_years("We expect 5 years of growth") is None  # no experience context


def test_instahyre_style_listing():
    """A skills-only listing must not top the list; its page text, once read, hides it."""
    p = {"skills": ["Python", "Django", "SQL", "Angular"], "keywords": ["python"], "years": 2.0, "max_over": 1.0}
    listing = m.derive({"title": "Python Developer", "company": "Accenture",
                        "description": "Skills: Python, Django, SQL, Angular\n\nConsulting."}, p, breakdown=True)
    assert listing["fit"] == "unknown" and listing["score"] < 80
    assert "short posting, years not stated x0.8" in listing["breakdown"]["multipliers"]
    page = m.derive({"title": "Python Developer", "company": "Accenture", "description":
                     "Skills: Python\n\n5+ years of strong hands-on experience in Python Development."}, p)
    assert (page["exp_min"], page["fit"]) == (5, "over") and page["score"] <= 35


def test_experience_range_table():
    table = [
        ("5+ years of experience.", (5, None)),
        ("8-12 years of experience in Backend Development", (8, 12)),
        ("2+ years of experience with Python. 6+ years of professional software development.", (6, None)),
        ("Minimum 3 yrs exp in Node.js", (3, None)),
        ("0-2 years of relevant experience", (0, 2)),
        ("We have been in business for 25 years. 1-3 years of experience needed.", (1, 3)),
        ("Founded 12 years ago, we expect great things.", None),
        ("Join 40 years of innovation", None),
        ("5+ years of strong hands-on experience in Python Development.", (5, None)),
    ]
    for text, want in table:
        assert m.experience_range(text) == want, text


def test_title_level_table():
    table = {"SDE 3": "senior", "SDE III": "senior", "SDE-2, Payments": "mid", "Software Engineer II": "mid",
             "Engineer IV": "senior", "Senior Backend Engineer": "senior", "Staff Engineer": "lead",
             "Python 3 Developer": "", "Web3 Engineer": "", "Associate Software Engineer": "junior",
             "Software Engineer": "", "MTS 2": "mid", "Engineer I": "junior", "SMTS": "senior",
             "Backend Intern": "intern", "Engineering Manager": "lead"}
    for title, want in table.items():
        assert m.title_level(title) == want, title


def test_internship_from_text_and_board_type():
    p = {"skills": [], "keywords": [], "years": 2.0}
    intern = lambda title, text="", level=None: m.derive({"title": title, "description": text, "level": level}, p)["intern"]
    assert intern("Backend Developer (AI Focus)", "This internship is ideal for candidates who love building.")
    assert intern("Full Stack & IoT Engineer", "All listed internships are unpaid; no salary or stipend is offered.")
    assert intern("Software Engineer", "A 6-month paid internship with a pre-placement offer after review.")
    assert intern("Python Developer", "Stipend of Rs. 15,000 per month")
    assert intern("Software Engineer", level="intern")  # the board's own job type
    # mentions of internships in a full-time posting are not internships
    assert not intern("Full Stack Developer", "0 to 2 years of experience (projects and internships count)")
    assert not intern("SDE I", "1+ years of non-internship professional software development experience")
    assert not intern("SDE II", "Mentor SDE1s and interns; raise the technical bar.")
    assert not intern("Software Engineer", "Experience from previous internships or multi-person projects")
    assert not intern("Software Engineer", "Annual learning stipend and home-office budget")


def test_level_hint_raises_never_lowers():
    p = {"skills": [], "keywords": [], "years": 2.0}
    assert m.derive({"title": "Software Engineer", "level": "senior"}, p)["senior"] == 1
    assert m.derive({"title": "Senior Software Engineer", "level": "mid"}, p)["level"] == "senior"
    assert m.derive({"title": "Backend Intern", "level": "mid"}, p)["intern"] == 1
    assert m.level_from_words("mid-senior level") == "mid"
    assert m.level_from_words(["Entry-level", "Mid-level"]) == "junior"


def test_classify_region_table():
    c = m.classify_region
    assert c("Bengaluru, Karnataka", False) == "india"
    assert c("Egypt, India, Pakistan", True) == "india"
    assert c("Remote (US only)", True) == "remote_restricted"
    assert c("Remote - CA", True) == "remote_restricted"
    assert c("Remote (Europe)", True) == "remote_restricted"
    assert c("Remote (Worldwide)", True) == "remote_open"
    assert c("Remote (APAC)", True) == "remote_open"
    assert c("Remote", True) == "remote_unclear"  # nothing says who can apply
    assert c("Remote", True, "You must be based in the United States.") == "remote_restricted"
    assert c("Remote", True, "Candidates must be located in India.") == "remote_open"
    assert c("Remote", True, "Tell us about yourself and join us remotely.") == "remote_unclear"  # pronoun "us" is no place
    assert c("Tokyo, Japan", False, relocation=True) == "abroad"
    assert c("Berlin", False) == "unknown"
    # a remote role tied to a named place abroad is limited to that place
    assert c("Barcelona", True) == "remote_restricted"
    assert c("Türkiye, Remote", True) == "remote_restricted"
    assert c("Anywhere in France, Belgium, Spain", True) == "remote_restricted"
    assert c("Remote - International", True) == "remote_open"
    assert c("Remote (Anywhere)", True) == "remote_open"
    assert c("Fully Remote", True) == "remote_unclear"
    assert c("Remote, Global", True) == "remote_open"


def test_residents_only_text_restricts():
    c = m.classify_region
    # live Workable text, typo included
    assert c("Remote", True, "This position in available only for Greek residents.") == "remote_restricted"
    assert c("Remote", True, "The role is only available to EU citizens.") == "remote_restricted"
    assert c("Remote", True, "Open only to United Kingdom residents") == "remote_restricted"
    assert c("Remote", True, "This position is available only for Indian residents.") == "remote_open"
    assert c("Remote", True, "Open to residents of all countries.") == "remote_open"


def test_open_signal_phrases():
    yes = ["Remote-first culture: Work from anywhere in the world.", "We hire globally.",
           "We are hiring worldwide", "open to candidates from anywhere", "Contractors are paid via Deel.",
           "regardless of your location", "We recruit talent internationally."]
    no = ["Our products reach millions of people worldwide.", "open to candidates anywhere in the United States",
          "You can work from anywhere in Europe.", "We have offices around the globe.", ""]
    assert all(m.open_signal(t) for t in yes), [t for t in yes if not m.open_signal(t)]
    assert not any(m.open_signal(t) for t in no), [t for t in no if m.open_signal(t)]


def test_open_signal_beats_only_a_stray_based_phrase():
    c = m.classify_region
    assert c("Remote", True, "You will work with US-based clients.") == "remote_restricted"
    assert c("Remote", True, "You will work with US-based clients. We hire globally.") == "remote_open"
    assert c("Remote", True, "Paid via Deel. You must be located in Canada.") == "remote_restricted"
    assert c("Remote", True, "Work from anywhere in the world. US residents only.") == "remote_restricted"
    # a named country in the location still wins: Zyte lists one posting per country
    assert c("Remote (Poland)", True, "Work from anywhere in the world.") == "remote_restricted"


def test_seniority_flags():
    assert m.is_senior("Sr. Software Engineer") and m.is_senior("Head of Engineering")
    assert not m.is_senior("Software Engineer II")
    assert m.is_senior("SDE 3") and m.is_senior("SDE III") and m.is_senior("Engineer IV")
    assert m.is_intern("Software Engineering Intern") and not m.is_intern("Internal Tools Engineer")


def test_years_from_work_history_ignores_education():
    text = ("Jane Doe\nWORK EXPERIENCE\nAcme - Engineer\nAug 2023 - Present\nGlobex\nJan 2022 - Jun 2022\n"
            "EDUCATION\nSome University\nAug 2017 - Jul 2021\nSKILLS\nPython")
    assert resume.guess_years(text, today=date(2026, 11, 11)) == 3.7
    assert resume.guess_years("I have 7+ years of experience in backend work") == 7


def test_roles_from_skills():
    roles = resume.guess_roles("Full Stack Engineer at Acme", ["Python", "Django", "Angular", "NestJS", "LLMs"])
    assert roles[0] == "full stack engineer"
    assert {"backend developer", "software engineer", "Node.js developer", "Python developer",
            "Angular developer"} <= set(roles)
    assert not {r for r in roles if "ai" in r.lower().split()}  # LLM skills never add AI roles
    assert "nestjs" in resume.keywords_for(roles, ["NestJS"])


def test_company_url_detection():
    p = parse_company_url
    assert p("https://3m.wd1.myworkdayjobs.com/en-US/Search/job/Pune/X_R1") == ("workday", "3m.wd1.myworkdayjobs.com/Search", "3m")
    assert p("https://allstate.wd5.myworkdayjobs.com/allstate_careers") == ("workday", "allstate.wd5.myworkdayjobs.com/allstate_careers", "allstate")
    assert p("https://jobs.smartrecruiters.com/BoschGroup/7440001-dev") == ("smartrecruiters", "BoschGroup", "BoschGroup")
    assert p("https://boards.greenhouse.io/stripe/jobs/123") == ("greenhouse", "stripe", "stripe")
    assert p("job-boards.greenhouse.io/Figma")[:2] == ("greenhouse", "figma")
    assert p("https://boards.greenhouse.io/embed/job_app?for=acme&token=1")[:2] == ("greenhouse", "acme")
    assert p("https://jobs.lever.co/spotify/abc")[:2] == ("lever", "spotify")
    assert p("https://jobs.ashbyhq.com/mercor")[:2] == ("ashby", "mercor")
    assert p("https://www.linkedin.com/jobs/view/1") is None
    assert p("https://3m.wd1.myworkdayjobs.com/") is None


def test_bare_remote_needs_a_word_on_eligibility():
    c = m.classify_region
    # the title names the place
    assert c("Remote", True, title="Full Stack Software Engineer - Canada") == "remote_restricted"
    assert c("Remote", True, title="Software Engineer - Latam") == "remote_restricted"
    assert c("Remote", True, title="Backend Engineer (Remote - US)") == "remote_restricted"
    assert c("Remote", True, title="Backend Engineer, India") == "india"
    # the text says India or hires anywhere
    assert c("Remote", True, "We are building our team in India.") == "remote_open"
    assert c("Remote", True, "Open to India-based engineers.") == "remote_open"
    assert c("Remote", True, "Remote across APAC.") == "remote_open"
    assert c("Remote", True, "Open to residents of all countries.") == "remote_open"
    # ...but not when it says the opposite
    assert c("Remote", True, "We can hire anywhere in Europe, except India.") == "remote_unclear"
    assert c("Remote", True, "Unfortunately we cannot hire in India.") == "remote_unclear"
    # nothing either way, or a place word that is not India
    assert c("Remote", True, "Great team, great product.") == "remote_unclear"
    assert c("Remote", True, "Ships to Indiana stores.") == "remote_unclear"
    # a place in the location still decides before the title
    assert c("Remote (Worldwide)", True, title="Engineer - Canada") == "remote_open"


def test_job_type_from_board_words():
    w = m.job_type_from_words
    assert w("Full-Time") == w("FullTime") == w("full_time") == w("fulltime") == w("Permanent") == "full_time"
    assert w("Contractor") == w("CONTRACT") == w("freelance") == w("Temporary") == w("contract to hire") == "contract"
    assert w("PartTime") == w("Part-time") == w("parttime") == "part_time"
    assert w(["Full-Time", "Contract"]) == "contract" and w("fulltime, parttime") == "part_time"
    assert w("Internship") == w("") == w(None) == w(float("nan")) == ""


def test_job_type_title_board_and_text():
    t = m.job_type
    assert t("Backend Engineer - Java (6-month contract)", hint="Full-time") == "contract"  # title outranks
    assert t("Senior Backend Developer - Freelance") == "contract"
    assert t("Python Developer (Part-time)") == "part_time"
    assert t("Technical Lead - Part-time", hint="contract") == "contract"  # contract over part-time
    assert t("Backend Engineer", hint="Contractor") == "contract"
    assert t("Backend Engineer", hint="Full Time") == "full_time"
    assert t("Software Engineer (Full-time)") == "full_time"
    # blockchain and legal-tooling words are not the job's terms
    assert t("Smart Contract Engineer") == "" and t("Solidity Developer", "Write smart contracts.") == ""
    assert t("Engineer, Contracts Management Platform") == ""
    # strong phrases in the text, only when the title and board say nothing
    assert t("Backend Developer", "This is a 6-month contract role with a chance to extend.") == "contract"
    assert t("Backend Developer", "Engagement type: Freelance") == "contract"
    assert t("Backend Developer", "Job type: contract") == "contract"  # the line the Arc source writes
    assert t("Backend Developer", "Built with Python.\n\nEmployment: Contract") == "contract"  # Workable's line
    assert t("Backend Developer", "We hire on a contract basis.") == "contract"
    assert t("Backend Developer", "This is a part-time position, 20 hours a week.") == "part_time"
    assert t("Backend Developer", "This is a full-time, permanent role.") == "full_time"
    # mentions that are not the job's terms
    assert t("Backend Developer", "We have full-time employees and contractors in 30 countries.") == ""
    assert t("Backend Developer", "3+ years of experience, ideally some as a freelancer.") == ""
    assert t("Backend Developer", "You will review vendor contracts and SLAs.") == ""


def test_derive_stores_job_type_and_hint_survives_recompute(env):
    from app import db, sync
    with db.connect() as conn:
        sync.store_job(conn, {"source": "x", "external_id": "1", "company": "Acme", "title": "Backend Engineer",
                              "description": "Python", "job_type": "Contractor"}, m.profile())
        sync.store_job(conn, {"source": "x", "external_id": "2", "company": "Beta", "title": "Backend Engineer",
                              "description": "Python. This is a 3 month contract."}, m.profile())
    m.recompute_all()
    with db.connect() as conn:
        got = {r["uid"]: (r["job_type"], r["job_type_hint"]) for r in conn.execute("SELECT * FROM jobs")}
    assert got == {"x:1": ("contract", "contract"), "x:2": ("contract", "")}


def test_job_type_hint_arrives_with_a_later_copy(env):
    from app import db, sync
    base = {"source": "x", "external_id": "1", "company": "Acme", "title": "Backend Engineer", "description": "Python"}
    with db.connect() as conn:
        sync.store_job(conn, base, m.profile())
        sync.store_job(conn, {**base, "job_type": "Part Time"}, m.profile())  # same uid, board now says
        sync.store_job(conn, {**base, "job_type": "Full Time"}, m.profile())  # the first board answer stays
        row = conn.execute("SELECT job_type, job_type_hint FROM jobs").fetchone()
    assert tuple(row) == ("part_time", "part_time")
