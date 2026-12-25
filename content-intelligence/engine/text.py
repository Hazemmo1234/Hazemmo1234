"""Arabic/English normalisation, language, intent and topic matching.

Everything here is rule based and deterministic, so a tag can always be explained.
"""
import re
import unicodedata

_TASHKEEL = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي",
                      "ـ": None, "گ": "ك", "ڤ": "ف", "پ": "ب", "چ": "ج",
                      **{chr(0x660 + i): str(i) for i in range(10)}})
_ARABIC = re.compile(r"[\u0621-\u064a]")
_LATIN = re.compile(r"[a-z]", re.I)


def normalize(s):
    """Canonical form used for matching and de-duplication, never for display."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = _TASHKEEL.sub("", s).translate(_MAP)
    s = re.sub(r"(.)\1{2,}", r"\1", s)          # ركبتييييي -> ركبتي
    s = re.sub(r"[^\w\s]|_", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Distinctly Egyptian words (after normalisation). Words shared with Gulf, Iraqi, Levantine or Sudanese
# speech (عندي, يعني, ليه, حضرتك) are only weak hints: they never decide on their own.
_EG_STRONG = set("مش ازاي ازيك عايز عايزه عاوز عاوزه دلوقتي دلوقت ده دي دول كده كدا بقي ايه النهارده انهارده امبارح "
                 "اوي بتاع بتاعي بتاعه بتاعت اهو برضو محدش مفيش مافيش دكتورنا هعمل اعملها احنا بيقولي".split())
_EG_WEAK = set("ليه عشان علشان اللي بس لو لسه حضرتك عندي يعني معلش فين قوي".split())
_OTHER_DIALECT = set("شو هيك ليش وش ايش شلون وين كيفك هسه بدي عم تسوي اسوي سويت مساوي مو موب ابغي ابي احين الحين هلق منيح كتير لاكن بزاف واش ديال راني شنو زين هاي هذول دوك "
                     "برشا نحب علاش كيفاش هاد يعطيك تعطيني".split())
_OTHER_PLACE = re.compile(r"(?:السعوديه|العراق|الاردن|سوريا|لبنان|فلسطين|الجزائر|المغرب|تونس|ليبيا|اليمن|الكويت|الامارات|قطر|البحرين|عمان|السودان)")
_EG_PLACE = re.compile(r"(?<!\w)(?:[وف]?(?:من|في|ب)? ?)(?:مصر|القاهره|اسكندريه|الاسكندريه|المنصوره|طنطا|الجيزه|اسيوط|الزقازيق)(?!\w)")
_EG_VERB = re.compile(r"^(?:بت|بي|بن|هت|هي|هن)\w{3,}$|^م\w{3,}ش$")
_NOT_EG = re.compile(r"^(?:بين|بينما|بيت|بيان|بيانات|بيضاء|بيض|بناء|بيئه|بيولوجي\w*|هناك|هيئه|هيكل\w*|مشمش)$")
_ARABIZI = re.compile(r"\b(?:rokba\w*|roqba\w*|rokbt\w*|wag3\w*|waga3\w*|btwga3\w*|bywga3\w*|bitwga3\w*|ezay|ezzay|leh|3ayez|3awez|"
                      r"mesh|msh|katf\w*|ktfy|dahr\w*|dahry|tamreen|tamarin|3adal\w*|elgym|3alag|3elag|a3mel|a3ml|kahel|salibi)\b", re.I)


def detect_language(s):
    """'arz' Egyptian Arabic, 'ar' other/standard Arabic, 'arabizi', 'en', or 'und'."""
    raw = s or ""
    n = normalize(raw)
    a, l = len(_ARABIC.findall(n)), len(_LATIN.findall(n))
    if a == 0 and l == 0:
        return "und"
    if a >= l * 0.4 and a > 2:
        words = n.split()
        strong = sum(w in _EG_STRONG for w in words)
        weak = sum(w in _EG_WEAK for w in words)
        verbs = sum(bool(_EG_VERB.match(w)) and not _NOT_EG.match(w) for w in words)
        return "arz" if strong or verbs >= 2 or (verbs and weak) else ("arz" if verbs and len(words) <= 6 else "ar")
    if _ARABIZI.search(raw):
        return "arabizi"
    ext = sum(1 for c in raw if c.isalpha() and ord(c) > 127)
    foreign = re.search(r"\b(?:de|la|el|que|para|und|der|die|les|des|com|não|kya|hai|ke|ki|ka|aur|cara|sakit|untuk)\b", n)
    english = re.search(r"\b(?:the|and|to|for|of|in|is|how|why|with|my|a|pain|exercise\w*|injury|rehab)\b", n)
    if ext > 0.25 * max(l, 1) or (foreign and not english):
        return "other"
    return "en"


_SPAM = re.compile(r"قال رسول الله|صليت علي النبي|مستغفر وحامد|حديث صحيح|ايه الكرسي|اشترك في قناتي|sub4sub|subscribe to my"
                   # adverts, channel-owner prompts and "where is your clinic" messages: not content questions
                   r"|باريشيا|سم النحل|اطلبه الان|للطلب|واتساب|whatsapp|hit subscribe|this clip is from|full episode"
                   r"|(?:فين|وين|اين) (?:مكان|عنوان|العياده|عياده)|(?:مكانك|عنوانك|عيادتك|عنوان العياده|مكان العياده|عنوان حضرتك|مكان حضرتك) ?(?:فين|وين|اين)|فين مكان|عايز(?:ه)? اجي لحضرتك|فين احصل|اوصل لحضرتك")


def is_spam(s):
    """Copy-pasted religious text and channel promotion carry no audience question."""
    return bool(_SPAM.search(normalize(s)))


def egypt_signal(s):
    """Is this text likely Egyptian? Needs a distinctive word or an Egyptian place, and nothing that points elsewhere."""
    n = normalize(s)
    if _OTHER_PLACE.search(n) or any(w in _OTHER_DIALECT for w in n.split()):
        return False
    return bool(any(w in _EG_STRONG for w in n.split()) or _EG_PLACE.search(n) or _ARABIZI.search(s or ""))


def is_question(s):
    if re.search(r"[?؟]", s or ""):
        return True
    n = normalize(s)
    return bool(re.search(r"(?:^| )(?:ازاي|ليه|ايه|هل|امتي|كام|فين|ينفع|اعمل ايه|ممكن اعرف|لماذا|كيف|ما هو|ما هي|متي)(?: |$)", n)
                or re.match(r"(?:how|why|what|when|should|can|is|does|do|anyone|has anyone)\b", n))


# Order matters: the first rule that matches wins, most specific first.
INTENT_RULES = [
    ("myth", r"خرافه|خرافات|حقيقه|هل صحيح|غلط|اخطاء|خطا|بيبوظ|بتبوظ|يبوظ|مضر|اضرار|ضرر|myth|debunk|truth|mistake|wrong|overrated|bad for|dangerous|useless|\blies?\b|\bvs\b"),
    ("return", r"رجوع|ارجع|الرجوع|العوده|هرجع|ارجاع|return to|return after|back to (?:sport|running|play)|بعد الاصابه|بعد العمليه|after surgery|after acl|clearance"),
    ("exercise", r"تمرين|تمارين|تمرينات|تقويه|سكوات|اطاله|جيم|exercise|workout|strengthen|stretch|squat|deadlift|training|mobility|drill|tamreen|tamarin"),
    ("treatment", r"علاج|تاهيل|عمليه|جراحه|حقن|دواء|مرهم|مسكن|طبيعي|جبيره|رباط ضاغط|مساج|حجامه|treat|rehab|therapy|surgery|injection|\bprp\b|cure|fix|heal|recover|massage|brace|cupping|3elag|3alag"),
    ("problem", r"وجع|الم(?: |$)|الام|بيوجع|بتوجع|توجع|بيوجعني|بتوجعني|طقطقه|بتطقطق|ورم|تورم|التهاب|خشونه|شد|تمزق|قطع|التواء|جزع|اصابه|انزلاق|تنميل|pain|hurt|ache|sore|injur|sprain|strain|tear|torn|tendin|swell|clicking|popping|wag3|waga3|bywga3|btwga3"),
]


def classify_intent(s):
    n = normalize(s)
    for name, rx in INTENT_RULES:
        if re.search(rx, n):
            return name
    return "informational"


def _stem_regex(stem):
    prefix_ok = stem.endswith("*")
    core = normalize(stem.rstrip("*"))
    if " " in core and core.startswith("ال"):      # "الكتف المتجمد" must also match "للكتف المتجمد"
        core = core[2:]
    esc = re.escape(core).replace(r"\ ", r"\s+")
    if _ARABIC.search(core):
        # Arabic clitics: conjunction/preposition + article, then an optional pronoun suffix.
        core_rx = rf"(?<!\w)(?:[وف]?(?:لل|[بكل]?ال|[بكله])?)?{esc}"
        return core_rx + (r"\w*" if prefix_ok else r"(?:ي|ك|ه|ها|نا|كم|هم|تي|تك|ته|تها)?(?!\w)")
    return rf"(?<!\w){esc}" + (r"\w*" if prefix_ok else r"s?(?!\w)")


class TopicMatcher:
    """A text belongs to a topic when every group of the topic has at least one hit."""

    def __init__(self, topics, groups):
        self.rules = {}
        for t in topics:
            compiled = []
            for grp in t.get("match", []):
                stems = []
                for s in grp:
                    stems += groups[s[1:]] if s.startswith("@") else [s]
                compiled.append(re.compile("|".join(_stem_regex(s) for s in stems)))
            exclude = [_stem_regex(s) for s in t.get("exclude", [])]
            self.rules[t["id"]] = (compiled, re.compile("|".join(exclude)) if exclude else None)

    def match(self, text):
        n = normalize(text)
        return [tid for tid, (grps, ex) in self.rules.items()
                if grps and all(g.search(n) for g in grps) and not (ex and ex.search(n))]


def excerpt(s, limit=280):
    s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()
    return s if len(s) <= limit else s[:limit - 1].rsplit(" ", 1)[0] + "…"


def redact(s):
    """Drop phone numbers, emails and handles from audience excerpts before storing them."""
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", s or "")
    s = re.sub(r"(?<!\w)\+?[\d٠-٩][\d٠-٩\s-]{8,}[\d٠-٩]", "[number]", s)
    return re.sub(r"(?<!\w)@[\w.\-]+", "@…", s)


def title_tokens(s):
    stop = set("في من علي الي عن بعد قبل مع هذا هذه بسبب خلال ان the a an of in on to for and with after at from is his he as by".split())
    return {re.sub(r"^(?:و?ال|لل)", "", w) for w in normalize(s).split() if len(w) > 2 and w not in stop}
