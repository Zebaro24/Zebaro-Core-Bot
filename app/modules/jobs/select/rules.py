"""The job filter's words and limits: the owner's stack, the title and role words, the tiers and
the warnings. Data only — the rules that use them are filter.py.
"""

import re

# The owner's main stack. A vacancy with both sides of it is the one to open first.
CORE_STACK: dict[str, tuple[str, ...]] = {
    "Python": ("python",),
    "FastAPI": ("fastapi", "fast api"),
    "React": ("react", "react.js", "reactjs"),
    "Next.js": ("next.js", "nextjs"),
}
BACKEND_CORE = ("Python", "FastAPI")
FRONTEND_CORE = ("React", "Next.js")

# Nice to have: raises the order, and two of them make a vacancy worth a look on their own.
BONUS_STACK: dict[str, tuple[str, ...]] = {
    "TypeScript": ("typescript",),
    "Full-stack": ("fullstack", "full stack", "full-stack"),
    "Django": ("django",),
    "PostgreSQL": ("postgresql", "postgres"),
    "Docker": ("docker",),
    "AWS": ("aws",),
    "LLM": ("llm", "llms", "openai", "gpt"),
    "AI agents": ("ai agent", "ai agents", "agentic", "langchain", "langgraph", "mcp"),
    "RAG": ("rag",),
}

AI_TITLE_WORDS = ("ai", "llm", "genai", "agentic", "ml", "machine learning")
# An AI title without Python in the text is sent on its own, not left in "review", when it names a
# coding job of the owner's level (22.12.2026): in a month of "review" he missed "AI Backend
# Developer (strong Junior / Middle)", "AI App Developer" and seven more. A specialist is not one.
AI_CODER_WORDS = (
    "developer", "developers", "dev", "engineer", "engineers", "programmer", "розробник", "розробниця",
    "розробника", "програміст", "програмістка", "інженер", "інженера", "разработчик", "программист", "инженер",
)  # fmt: skip
# Python would forgive a third year; without it the vacancy has to be squarely his level.
AI_NO_PYTHON_MAX_YEARS = 2

# Python is the base of every position the owner takes (22.10.2026): of the vacancies that did
# not name it he applied to 17% (JS/Node full-stack, frontend), and to 3 of 35 lately.
PYTHON_WORDS = ("python", "fastapi", "fast api", "django", "flask")
# A title built on the frontend alone. Full-stack and backend titles are judged by the text.
FRONTEND_TITLE_WORDS = (
    "frontend", "front-end", "front end", "фронтенд", "фронт-енд", "react", "react.js", "reactjs",
    "next.js", "nextjs", "javascript", "js", "typescript", "html", "css", "ui developer", "ui engineer",
    "landing page", "landing pages",
)  # fmt: skip
_NOT_FRONTEND_ONLY = ("full", "fullstack", "full stack", "full-stack", "backend", "back-end", "back end")

# Checked in the title only. The description of almost any vacancy mentions "senior engineers
# on the team", so looking there would reject everything — extract.senior_in_description
# looks only for "we are looking for a senior".
SENIOR_WORDS = ("senior", "sr", "сеньйор", "сеньор")
LEAD_WORDS = (
    "lead", "team lead", "tech lead", "head", "principal", "staff", "architect", "director",
    "cto", "vp", "тімлід", "тимлид", "лід", "керівник", "leader",
)  # fmt: skip
# Juniors are welcome: a strong junior with two years of work is the owner's level. An
# internship or a trainee position is not — "Trainee/Junior" included (06.10.2026).
INTERN_WORDS = (
    "trainee", "intern", "internship", "стажер", "стажёр", "стажист", "стажування", "стажировка",
)  # fmt: skip
JUNIOR_WORDS = ("junior", "jr", "джуніор", "джун")
MIDDLE_WORDS = ("middle", "mid", "мідл", "мидл")
WRONG_ROLE_WORDS = (
    "qa", "aqa", "tester", "test engineer", "sdet", "ai training", "data labeling", "розмітка",
    "annotator", "анотатор", "викладач", "тренер", "mentor", "ментор", "instructor", "інструктор",
    "teacher", "tutor", "for kids", "для дітей", "odoo", "1c", "1с", "recruiter", "рекрутер",
    "sales", "manager", "менеджер", "product owner", "designer", "дизайнер", "business analyst",
    "systems analyst", "system analyst", "data analyst", "producer", "аналітик", "analytics engineer",
    "advocate", "consultant",
    "content", "creator", "writer", "copywriter", "motion", "customer success",
    # A security role, not a security domain: "Full-stack JS developer (Security domain)" is code.
    "security engineer", "security analyst", "security specialist", "cybersecurity", "secops",
    "pentester", "penetration tester", "soc analyst",
    "growth hacker", "engagement specialist", "бухгалтер", "accountant", "artist", "illustrator",
    "talent acquisition", "hr",
    # "AI" in the title brought these to "review" (22.12.2026).
    "scriptwriter", "screenwriter", "lawyer", "курсу",
)  # fmt: skip
# "Support Engineer" is a developer when the job is fixing and improving the product, and a
# help desk otherwise — told apart by the description (see _plain_support).
# Whole words: a keyword never matches with a letter after it, so every form is listed.
SUPPORT_WORDS = ("support", "сапорт", "підтримка", "підтримки", "підтримку", "підтримці")
_DEVELOPER_WORK = re.compile(
    r"\b(develop\w*|bug ?fix\w*|fix(ing)? bugs|codebase|pull requests?|розробк\w*|розробля\w*|"
    r"виправля\w*|доробк\w*|implement\w*)\b"
)
# A title that names another main stack. The owner answered none of these in a week of
# decisions (0 of ~25 by 23.09.2026) even with React beside it: "React and C#", "Python &
# Angular". Node.js is not here — "Node + React" full-stack positions he does take.
OTHER_STACK_WORDS = (
    "java", "kotlin", "c#", ".net", "php", "laravel", "angular", "vue", "vue.js",
    "react native", "flutter", "android", "ios", "mobile developer", "ruby", "rails", "golang",
    "wordpress", "webflow", "shopify", "c++", "c/c++",
)  # fmt: skip
# Roles none of the three CVs is for (the owner's routing table, 13.11.2026): data and ML,
# research, infrastructure. An AI / LLM word in the title keeps one — "AI/ML Engineer",
# "Research Engineer (LLM)" go to the AI CV.
OFF_TRACK_WORDS = (
    "data engineer", "data engineering", "big data", "etl", "ml engineer", "ml engineers", "mlops",
    "machine learning engineer", "data scientist", "data science", "computer vision", "research",
    "researcher", "devops", "sre", "site reliability", "infrastructure engineer",
    "cloud engineer", "scientist", "scientists",
)  # fmt: skip
_OFF_TRACK_RESCUE = ("ai", "llm", "llms", "genai", "gen ai", "agentic")
# Engineering that is not software — what the AI turned down as "not a developer role" in the
# week of 09–16.11.2026, mostly from LinkedIn (Hardware / Embedded / Transport Engineer, UAV
# Systems). Python in the title keeps one: the owner applied to "Python / Embedded Engineer".
HARDWARE_WORDS = (
    "hardware", "embedded", "firmware", "fpga", "mechanical", "electrical", "electronics", "robotics",
    "network engineer", "transport engineer", "telecom", "silicon", "validation engineer",
    "verification engineer", "uav", "energy system", "power system", "modeller", "modeler", "modelling",
)  # fmt: skip
# Other trades that only Python in the title makes the owner's: "Middle SAP Engineer (ABAP)", "SCADA
# Engineer", "SEO & AI Search Specialist", but "Python Developer (SEO tools)" is code (22.12.2026).
OTHER_TRADE_WORDS = ("seo", "scada", "sap", "abap", "arduplane", "ardupilot", "ignition", "data analytics")
# Work around software that is not writing it: Product Analyst, Адміністратор IdM, AI Solutions
# Coordinator. The owner's work is Python code — scraping, bots, sites, apps, automation (16.11.2026).
NOT_CODING_WORDS = (
    "analyst", "analysts", "аналітики", "аналітика", "аналитик", "аналитики", "bi", "power bi",
    "mathematician", "administrator", "адміністратор", "администратор", "sysadmin", "coordinator",
    "координатор", "marketing automation",
)  # fmt: skip
# A title has to name the work: one of these, or an AI word. "Product Marketing Specialist",
# "Talent Scientist", "Адміністратор IdM" name none.
DEV_TITLE_WORDS = (
    "developer", "developers", "development", "dev", "engineer", "engineers", "engineering",
    "programmer", "coder", "software", "automation", "scraping", "scraper", "parser", "bot", "bots",
    "backend", "back-end", "fullstack", "full-stack", "full stack", "python", "django", "fastapi",
    "розробник", "розробниця", "розробника", "розробка", "розробки", "програміст", "програмістка",
    "інженер", "інженера", "разработчик", "программист", "инженер", "автоматизація", "автоматизації",
    "автоматизация", "парсинг", "бот", "боти", "ботів",
)  # fmt: skip
WRONG_COMPANY_WORDS = ("фоп", "school")
# Military units hire through the same boards: "Fullstack Developer до 1 окремий медичний
# батальйон", "Інженер БпЛА — 116 ОМБр". Never for the owner.
MILITARY_WORDS = (
    "обр", "омбр", "обтвр", "огшб", "ошб", "батальйон", "бригада", "бригаду", "бригади", "зсу", "тро",
    "бпла", "полк", "нгу", "дшв", "сил оборони",
    "військова", "військовий", "військової", "військову", "військових", "військові", "військовою",
    "штурмова", "штурмовий", "штурмової", "штурмову", "штурмових", "штурмові",
)  # fmt: skip

# Wellfound and the other international boards list vacancies hiring on another continent —
# "Remote only • India" is a job for someone living there, not a remote job for Europe.
FAR_LOCATION_WORDS = (
    "india", "bangalore", "bengaluru", "hyderabad", "mumbai", "delhi", "noida", "gurgaon",
    "chennai", "pune", "kolkata", "ahmedabad", "pakistan", "lahore", "karachi", "bangladesh",
    "dhaka", "nigeria", "lagos", "kenya", "nairobi", "philippines", "manila", "indonesia",
    "jakarta", "vietnam", "hanoi", "argentina", "brazil", "mexico", "colombia", "chile",
    "latam", "latin america", "south america", "south africa", "united states", "usa", "canada",
)  # fmt: skip
# A location line that does not say remote is an office: "Dublin", "In office • London", DOU's
# "Київ, Львів" — all of those were turned down.
REMOTE_WORDS = ("remote", "віддалено", "дистанційно", "удаленно", "relocation", "релокація")

# A vacancy still hanging on the board months later is either filled or never was real.
MAX_AGE_DAYS = 60

# The most experience the owner can show: 4 years asked is already too much (06.10.2026). Of
# the vacancies asking 4+ he applied to 7 and turned down 38.
MAX_YEARS = 3
# His English: B2 is the edge (a warning), anything above is a skip.
MAX_ENGLISH = "B2"
# Less text than this is a page that did not load, not a vacancy without a stack.
MIN_DESCRIPTION = 200
# Required technologies the CV does not name that still leave a vacancy on target: one is an
# answer in the letter or the interview, two are a different stack.
MAX_GAPS = 1

TOP = "top"
SENT = "sent"
REVIEW = "review"
REJECTED = "rejected_by_filter"
TIER_ORDER = {TOP: 0, SENT: 1, REVIEW: 2, REJECTED: 3}
SURFACED = (TOP, SENT, REVIEW)

# Warnings: what to check on the vacancy page before applying.
WARN_ENGLISH = "english"  # B2 asked, the owner has B1
# Remote, but DOU's "за кордоном" is not ticked. Nearly every DOU vacancy (the board he answers
# best) lacks it, so it is a note in the conditions line and never costs the top tier.
WARN_ABROAD = "abroad"
WARN_UKRAINE = "ukraine"  # the description talks about being in Ukraine
WARN_NO_DESCRIPTION = "no_description"  # the page did not load: judged by the title alone
WARN_NO_PYTHON = "no_python"  # an AI title whose text never names Python
WARN_PYTHON_PLUS = "python_plus"  # Python only under "nice to have": the main stack is another
WARN_EARLY_STARTUP = "early_startup"  # founding / seed / stealth: "review" at best, never rejected

# An early startup by its own words (05.11.2026). Plain "startup" is not one: outsourcers write
# "we work with startups" — the owner applied to those as often as to anything else (37%), and
# to the vacancies with these words half as often (19% of 32 since September).
EARLY_STARTUP_WORDS = (
    "founding", "pre-seed", "preseed", "seed stage", "seed-stage", "seed round", "seed funding",
    "seed-funded", "early-stage", "early stage", "stealth", "first engineer", "first engineering hire",
    "first hire", "рання стадія", "ранній стадії", "ранньої стадії",
)  # fmt: skip
