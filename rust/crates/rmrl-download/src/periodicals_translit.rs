//! Clean English transliterations for all 77 RMRL Periodicals.
//!
//! Maps each exact Tamil periodical title from `rmrl.in/en/dl/periodicals`
//! to its human-reviewed English/Tanglish spelling and provides Archive.org
//! ASCII identifier slug helpers.

const PERIODICAL_TRANSLITERATIONS: &[(&str, &str)] = &[
    ("அசோகா", "Asoka"),
    ("அருணோதயம்", "Arunodayam"),
    ("அஜந்தா", "Ajanta"),
    ("ஆதி திராவிடன்", "Adi Dravidan"),
    ("உமா", "Uma"),
    ("ஊழியன்", "Oozhiyan"),
    ("கமலாஸனி", "Kamalasani"),
    ("கலாநிதி", "Kalanidhi"),
    ("கலாநிலயம்", "Kalanilayam"),
    ("கலைமகள்", "Kalaimagal"),
    ("கற்பகம்", "Karpagam"),
    ("காதம்பரி", "Kadambari"),
    ("கிருஷிகன்", "Krishikan"),
    ("குமரன்", "Kumaran"),
    ("குமரிமலர்", "Kumarimalar"),
    ("க்ஷத்திரிய மித்திரன்", "Kshatriya Mitran"),
    ("சக்தி", "Shakthi"),
    ("சத்தியவர்த்தமானி", "Sathiya Varthamani"),
    ("சிந்தாமணி", "Chintamani"),
    ("சிவநேசன்", "Sivanesan"),
    ("சிவாகமவித்யா", "Sivagama Vidya"),
    ("சிவாஜி", "Sivaji"),
    ("சுகுண சுந்தரம்", "Suguna Sundaram"),
    ("சுதேசமித்திரன்", "Swadesamitran"),
    ("செங்குந்த மித்திரன்", "Senguntha Mitran"),
    ("செம்மலர்", "Semmalar"),
    ("சைவசாஸ்திர பரிபாலனம்", "Saiva Sastra Paripalanam"),
    ("சைவப் பிரகாசம்", "Saiva Prakasam"),
    ("சைவம்", "Saivam"),
    ("ஞாயிறு", "Gnayiru"),
    ("ஞானசம்பந்தம்", "Gnanasambandam"),
    ("ஞானபாநு", "Gnanabanu"),
    ("ஞானமிர்தம்", "Gnanamirtham"),
    ("தமிழகம்", "Tamilagam"),
    ("தமிழரசு", "Tamilarasu"),
    ("தமிழர் நேசன்", "Tamilar Nesan"),
    ("தமிழியல்", "Tamilial (Journal of Tamil Studies)"),
    ("தமிழ் நாடு", "Tamil Nadu"),
    ("தமிழ் முரசு", "Tamil Murasu"),
    ("தமிழ்மகவு", "Tamilmagavu"),
    ("தனவைசிய ஊழியன்", "Dhanavaisiya Oozhiyan"),
    ("திராவிடநாடு", "Dravida Nadu"),
    ("திராவிடன்", "Dravidan"),
    ("திருநாவுக்கரசு", "Thirunavukkarasu"),
    ("திருப்புகழமிர்தம்", "Thiruppugazhamirtham"),
    ("திருமகள்", "Thirumagal"),
    ("தீக்கதிர்", "Theekathir"),
    ("தென்றல்", "Thendral"),
    ("தேனீ", "Theni"),
    ("தொழிலாசிரியன்", "Thozhilasiriyan"),
    ("நச்சினார்க்கினியன்", "Nachinarkkiniyan"),
    ("நம் நாடு", "Nam Nadu"),
    ("நவசக்தி", "Navasakthi"),
    ("நூருல் இஸ்லாம்", "Noorul Islam"),
    ("பஞ்சாமிர்தம்", "Panchamirtham"),
    ("பாரத மணி", "Bharatha Mani"),
    ("பாரிஜாதம்", "Parijatham"),
    ("பித்தன்", "Pithan"),
    ("பேசும்படம்", "Pesumpadam"),
    ("பொது நலம்", "Podhu Nalam"),
    ("போர்வாள்", "Porvaal"),
    ("மங்கை", "Mangai"),
    ("மன்றம்", "Manram"),
    ("மாதர் மறுமணம்", "Madhar Marumanam"),
    ("மார்க்சிஸ்ட்", "Marxist"),
    ("முத்தாரம்", "Muthaaram"),
    ("முரசொலி", "Murasoli"),
    ("முஸ்லிம் முரசு", "Muslim Murasu"),
    ("மேழிச்செல்வம்", "Mezhichelvam"),
    ("யாதவமித்திரன்", "Yadhava Mitran"),
    ("லக்ஷ்மி", "Lakshmi"),
    ("விவேக சிந்தாமணி", "Viveka Chintamani"),
    ("வைசியமித்திரன்", "Vaisiya Mitran"),
    ("ஜகன்மோகினி", "Jaganmohini"),
    ("ஜநவிநோதிநி", "Janavinodhini"),
    ("ஜன சக்தி", "Janasakthi"),
    ("ஹரிஸமய திவாகரம்", "Harisamaya Divakaram"),
];

/// Returns the curated English transliteration for `tamil_title`, falling back
/// to `fallback_english` if an unlisted title is encountered.
pub fn transliterate_periodical(tamil_title: &str, fallback_english: &str) -> String {
    let key = tamil_title.trim();
    for (ta, en) in PERIODICAL_TRANSLITERATIONS {
        if *ta == key {
            return (*en).to_string();
        }
    }
    let fb = fallback_english.trim().trim_matches('_').trim();
    if fb.is_empty() {
        "Tamil Periodical".to_string()
    } else {
        fb.to_string()
    }
}

/// Converts arbitrary text into a lowercase ASCII hyphen-separated slug (`[a-z0-9-]`).
pub fn slugify_ascii(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut prev_dash = true;
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            prev_dash = false;
        } else if !prev_dash {
            out.push('-');
            prev_dash = true;
        }
    }
    while out.ends_with('-') {
        out.pop();
    }
    out
}

/// Builds an Archive.org item identifier (`<= 100` chars) for a periodical issue:
/// `rmrl-periodical-<000001>-<english-name>-<vol-no-date>`.
pub fn build_periodical_ia_identifier(
    order_index: usize,
    english_name: &str,
    volume: &str,
    date_display: &str,
) -> String {
    let prefix = format!("rmrl-periodical-{order_index:06}");
    let combined = format!("{english_name} {volume} {date_display}");
    let slug = slugify_ascii(&combined);
    if slug.is_empty() {
        return prefix;
    }

    let max_total = 100usize;
    let avail = max_total.saturating_sub(prefix.len() + 1);
    if slug.len() <= avail {
        return format!("{prefix}-{slug}");
    }

    let cut = &slug[..avail];
    let clean = match cut.rfind('-') {
        Some(pos) if pos >= 8 => &cut[..pos],
        _ => cut.trim_end_matches('-'),
    };
    if clean.is_empty() {
        prefix
    } else {
        format!("{prefix}-{clean}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_all_77_transliterations_present() {
        assert_eq!(PERIODICAL_TRANSLITERATIONS.len(), 77);
        assert_eq!(transliterate_periodical("அசோகா", "Acoka"), "Asoka");
        assert_eq!(
            transliterate_periodical("சுதேசமித்திரன்", "Cutecamittran"),
            "Swadesamitran"
        );
    }

    #[test]
    fn test_build_periodical_ia_identifier() {
        assert_eq!(
            build_periodical_ia_identifier(1, "Asoka", "Vol. 1, no. 3", "Mar. 1948"),
            "rmrl-periodical-000001-asoka-vol-1-no-3-mar-1948"
        );
        assert_eq!(
            build_periodical_ia_identifier(512, "Swadesamitran", "", "04 Jan. 1931"),
            "rmrl-periodical-000512-swadesamitran-04-jan-1931"
        );
        let long = build_periodical_ia_identifier(
            999,
            "Tamilial (Journal of Tamil Studies)",
            "Vol. 123, Special Commemorative Centenary Issue No. 456",
            "24th September 1999",
        );
        assert!(long.len() <= 100);
        assert!(!long.ends_with('-'));
        assert!(long.starts_with("rmrl-periodical-000999-"));
    }
}
