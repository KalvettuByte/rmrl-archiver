"""Clean English transliterations for all 77 RMRL Periodicals.

Maps each exact Tamil periodical title from `rmrl.in/en/dl/periodicals`
to its human-reviewed English/Tanglish spelling and provides Archive.org
ASCII identifier slug helpers.
"""

from __future__ import annotations

PERIODICAL_TRANSLITERATIONS: dict[str, str] = {
    "அசோகா": "Asoka",
    "அருணோதயம்": "Arunodayam",
    "அஜந்தா": "Ajanta",
    "ஆதி திராவிடன்": "Adi Dravidan",
    "உமா": "Uma",
    "ஊழியன்": "Oozhiyan",
    "கமலாஸனி": "Kamalasani",
    "கலாநிதி": "Kalanidhi",
    "கலாநிலயம்": "Kalanilayam",
    "கலைமகள்": "Kalaimagal",
    "கற்பகம்": "Karpagam",
    "காதம்பரி": "Kadambari",
    "கிருஷிகன்": "Krishikan",
    "குமரன்": "Kumaran",
    "குமரிமலர்": "Kumarimalar",
    "க்ஷத்திரிய மித்திரன்": "Kshatriya Mitran",
    "சக்தி": "Shakthi",
    "சத்தியவர்த்தமானி": "Sathiya Varthamani",
    "சிந்தாமணி": "Chintamani",
    "சிவநேசன்": "Sivanesan",
    "சிவாகமவித்யா": "Sivagama Vidya",
    "சிவாஜி": "Sivaji",
    "சுகுண சுந்தரம்": "Suguna Sundaram",
    "சுதேசமித்திரன்": "Swadesamitran",
    "செங்குந்த மித்திரன்": "Senguntha Mitran",
    "செம்மலர்": "Semmalar",
    "சைவசாஸ்திர பரிபாலனம்": "Saiva Sastra Paripalanam",
    "சைவப் பிரகாசம்": "Saiva Prakasam",
    "சைவம்": "Saivam",
    "ஞாயிறு": "Gnayiru",
    "ஞானசம்பந்தம்": "Gnanasambandam",
    "ஞானபாநு": "Gnanabanu",
    "ஞானமிர்தம்": "Gnanamirtham",
    "தமிழகம்": "Tamilagam",
    "தமிழரசு": "Tamilarasu",
    "தமிழர் நேசன்": "Tamilar Nesan",
    "தமிழியல்": "Tamilial (Journal of Tamil Studies)",
    "தமிழ் நாடு": "Tamil Nadu",
    "தமிழ் முரசு": "Tamil Murasu",
    "தமிழ்மகவு": "Tamilmagavu",
    "தனவைசிய ஊழியன்": "Dhanavaisiya Oozhiyan",
    "திராவிடநாடு": "Dravida Nadu",
    "திராவிடன்": "Dravidan",
    "திருநாவுக்கரசு": "Thirunavukkarasu",
    "திருப்புகழமிர்தம்": "Thiruppugazhamirtham",
    "திருமகள்": "Thirumagal",
    "தீக்கதிர்": "Theekathir",
    "தென்றல்": "Thendral",
    "தேனீ": "Theni",
    "தொழிலாசிரியன்": "Thozhilasiriyan",
    "நச்சினார்க்கினியன்": "Nachinarkkiniyan",
    "நம் நாடு": "Nam Nadu",
    "நவசக்தி": "Navasakthi",
    "நூருல் இஸ்லாம்": "Noorul Islam",
    "பஞ்சாமிர்தம்": "Panchamirtham",
    "பாரத மணி": "Bharatha Mani",
    "பாரிஜாதம்": "Parijatham",
    "பித்தன்": "Pithan",
    "பேசும்படம்": "Pesumpadam",
    "பொது நலம்": "Podhu Nalam",
    "போர்வாள்": "Porvaal",
    "மங்கை": "Mangai",
    "மன்றம்": "Manram",
    "மாதர் மறுமணம்": "Madhar Marumanam",
    "மார்க்சிஸ்ட்": "Marxist",
    "முத்தாரம்": "Muthaaram",
    "முரசொலி": "Murasoli",
    "முஸ்லிம் முரசு": "Muslim Murasu",
    "மேழிச்செல்வம்": "Mezhichelvam",
    "யாதவமித்திரன்": "Yadhava Mitran",
    "லக்ஷ்மி": "Lakshmi",
    "விவேக சிந்தாமணி": "Viveka Chintamani",
    "வைசியமித்திரன்": "Vaisiya Mitran",
    "ஜகன்மோகினி": "Jaganmohini",
    "ஜநவிநோதிநி": "Janavinodhini",
    "ஜன சக்தி": "Janasakthi",
    "ஹரிஸமய திவாகரம்": "Harisamaya Divakaram",
}


def transliterate_periodical(tamil_title: str, fallback_english: str = "") -> str:
    """Return the curated English transliteration for `tamil_title`, or `fallback_english`."""
    key = tamil_title.strip()
    if key in PERIODICAL_TRANSLITERATIONS:
        return PERIODICAL_TRANSLITERATIONS[key]
    fb = fallback_english.strip().strip("_").strip()
    return fb if fb else "Tamil Periodical"


def slugify_ascii(text: str) -> str:
    """Convert arbitrary text into a lowercase ASCII hyphen-separated slug (`[a-z0-9-]`)."""
    out: list[str] = []
    prev_dash = True
    for ch in text:
        if ch.isascii() and ch.isalnum():
            out.append(ch.lower())
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).rstrip("-")


def build_periodical_ia_identifier(
    order_index: int,
    english_name: str,
    volume: str,
    date_display: str,
) -> str:
    """Build an Archive.org item identifier (`<= 100` chars) for a periodical issue."""
    prefix = f"rmrl-periodical-{order_index:06d}"
    slug = slugify_ascii(f"{english_name} {volume} {date_display}")
    if not slug:
        return prefix
    avail = 100 - len(prefix) - 1
    if len(slug) <= avail:
        return f"{prefix}-{slug}"
    cut = slug[:avail]
    pos = cut.rfind("-")
    clean = cut[:pos] if pos >= 8 else cut.rstrip("-")
    return f"{prefix}-{clean}" if clean else prefix
