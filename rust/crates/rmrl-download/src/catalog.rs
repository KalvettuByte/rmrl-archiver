use std::collections::HashSet;
use std::sync::OnceLock;

use clap::ValueEnum;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const CLOUDFRONT_BASE: &str = "https://d2pqb2rl3mcws3.cloudfront.net";

/// Supported RMRL Digital Library collections.
#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum CollectionKind {
    Books,
    ColonialRecords,
    MadrasAssemblyDebates,
}

impl CollectionKind {
    pub fn catalog_url(self, page: u32) -> String {
        match self {
            Self::Books => format!("https://rmrl.in/en/dl/books?page={page}"),
            Self::ColonialRecords => {
                format!("https://rmrl.in/en/dl/official-publications/colonial-records?page={page}")
            }
            Self::MadrasAssemblyDebates => format!(
                "https://rmrl.in/en/dl/official-publications/madras-assembly-debates?page={page}"
            ),
        }
    }

    pub fn router_state_tree(self) -> &'static str {
        match self {
            Self::Books => "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
            Self::ColonialRecords => "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22official-publications%22%2C%7B%22children%22%3A%5B%22colonial-records%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
            Self::MadrasAssemblyDebates => "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22official-publications%22%2C%7B%22children%22%3A%5B%22madras-assembly-debates%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
        }
    }

    pub fn default_end_page(self) -> u32 {
        match self {
            Self::Books => 751,
            Self::ColonialRecords => 15,
            Self::MadrasAssemblyDebates => 52,
        }
    }

    pub fn cloudfront_asset_path(self, book_id: &str) -> String {
        match self {
            Self::Books => book_id.to_string(),
            Self::ColonialRecords => format!("OP/{book_id}"),
            Self::MadrasAssemblyDebates => format!("OP/Assembly/{book_id}"),
        }
    }

    pub fn heartbeat_url(self) -> &'static str {
        match self {
            Self::Books => "https://d2pqb2rl3mcws3.cloudfront.net/1216/files/page/1.png",
            Self::ColonialRecords => {
                "https://d2pqb2rl3mcws3.cloudfront.net/OP/31763/files/page/1.png"
            }
            Self::MadrasAssemblyDebates => {
                "https://d2pqb2rl3mcws3.cloudfront.net/OP/Assembly/121569_19380301/files/page/1.png"
            }
        }
    }

    pub fn collection_tag(self) -> Option<&'static str> {
        match self {
            Self::Books => None,
            Self::ColonialRecords => Some("rmrl-publication-colonial-record"),
            Self::MadrasAssemblyDebates => Some("rmrl-publication-madras-assembly"),
        }
    }

    pub fn ia_identifier(self, order_index: usize) -> Option<String> {
        self.collection_tag()
            .map(|prefix| format!("{prefix}-{order_index:06}"))
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct BookMeta {
    pub id: String,
    pub title: String,
    pub author: String,
    pub year: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub date_iso: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub date_display: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub volume: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub pages_spec: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub acc_no: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub place: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub publisher: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub subjects: Vec<String>,
}

fn id_book_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""Id_book"\s*:\s*(\d+)"#).unwrap())
}

fn assembly_id_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""ID"\s*:\s*"([^"]+)""#).unwrap())
}

fn fliphtml5_var_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?s)var\s+fliphtml5_pages\s*=\s*(\[.*?\]);").unwrap())
}

fn fliphtml5_key_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#"(?s)["']?fliphtml5_pages["']?\s*:\s*(\[.*?\])"#).unwrap())
}

fn total_pages_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#"totalPageCount["']?\s*[:=]\s*(\d+)"#).unwrap())
}

fn direct_page_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"files/(?:page|thumb)/(\d+)\.(?:png|jpg)").unwrap())
}

/// Extracts a brace-balanced JSON object slice surrounding `anchor_pos`.
fn extract_enclosing_json_object(text: &str, anchor_pos: usize) -> Option<&str> {
    let bytes = text.as_bytes();
    let start = bytes[..anchor_pos].iter().rposition(|&b| b == b'{')?;
    let mut depth = 0i32;
    let mut in_string = false;
    let mut escaped = false;

    for (rel_idx, &b) in bytes[start..].iter().enumerate() {
        if in_string {
            if escaped {
                escaped = false;
            } else if b == b'\\' {
                escaped = true;
            } else if b == b'"' {
                in_string = false;
            }
            continue;
        }
        match b {
            b'"' => in_string = true,
            b'{' => depth += 1,
            b'}' => {
                depth -= 1;
                if depth == 0 {
                    return text.get(start..start + rel_idx + 1);
                }
            }
            _ => {}
        }
    }
    None
}

fn first_non_empty(obj: &Value, keys: &[&str]) -> Option<String> {
    for k in keys {
        if let Some(v) = obj.get(*k).and_then(|x| x.as_str()) {
            let trimmed = v.trim();
            if !trimmed.is_empty() {
                return Some(trimmed.to_string());
            }
        }
    }
    None
}

fn parse_iso_date_from_id(id: &str) -> (String, String) {
    if let Some((_, date_part)) = id.rsplit_once('_')
        && date_part.len() == 8
        && date_part.chars().all(|c| c.is_ascii_digit())
    {
        let y = &date_part[0..4];
        let m = &date_part[4..6];
        let d = &date_part[6..8];
        return (y.to_string(), format!("{y}-{m}-{d}"));
    }
    (String::new(), String::new())
}

fn collect_subjects(obj: &Value) -> Vec<String> {
    let mut out = Vec::new();
    for key in ["BT", "NT", "subject1", "subject2", "Geo_subject1", "Format"] {
        if let Some(val) = obj.get(key).and_then(|v| v.as_str()) {
            let trimmed = val.trim();
            if !trimmed.is_empty() && trimmed != "Book" && !out.iter().any(|s| s == trimmed) {
                out.push(trimmed.to_string());
            }
        }
    }
    out
}

/// Parses book or official publication metadata records from a Next.js RSC stream response.
pub fn parse_catalog_rsc_for(collection: CollectionKind, raw_text: &str) -> Vec<BookMeta> {
    let mut books = Vec::new();
    let mut seen = HashSet::new();

    match collection {
        CollectionKind::Books | CollectionKind::ColonialRecords => {
            for cap in id_book_regex().captures_iter(raw_text) {
                let Some(m) = cap.get(0) else { continue };
                let Some(id_match) = cap.get(1) else { continue };
                let b_id = id_match.as_str().to_string();
                if seen.contains(&b_id) {
                    continue;
                }

                let Some(obj_str) = extract_enclosing_json_object(raw_text, m.start()) else {
                    continue;
                };
                let Ok(data) = serde_json::from_str::<Value>(obj_str) else {
                    continue;
                };

                let title = first_non_empty(&data, &["Title_Tam", "Search_Title_Tam", "Title_Rom"])
                    .unwrap_or_else(|| format!("Book_{b_id}"));
                let author = first_non_empty(&data, &["Author_Tam", "Search_author_Tam", "Author_Rom"])
                    .unwrap_or_default();
                let year = match data.get("year") {
                    Some(Value::String(s)) => {
                        let t = s.trim();
                        if t == "None" { String::new() } else { t.to_string() }
                    }
                    Some(Value::Number(n)) => n.to_string(),
                    _ => String::new(),
                };

                seen.insert(b_id.clone());
                books.push(BookMeta {
                    id: b_id,
                    title,
                    author,
                    year,
                    date_iso: String::new(),
                    date_display: String::new(),
                    volume: String::new(),
                    pages_spec: first_non_empty(&data, &["Page"]).unwrap_or_default(),
                    acc_no: first_non_empty(&data, &["Acc_no"]).unwrap_or_default(),
                    place: first_non_empty(&data, &["place_Tam"]).unwrap_or_default(),
                    publisher: first_non_empty(&data, &["publisher_Tam", "Search_pub_Tam"])
                        .unwrap_or_default(),
                    subjects: collect_subjects(&data),
                });
            }
        }
        CollectionKind::MadrasAssemblyDebates => {
            for cap in assembly_id_regex().captures_iter(raw_text) {
                let Some(m) = cap.get(0) else { continue };
                let Some(id_match) = cap.get(1) else { continue };
                let b_id = id_match.as_str().trim().to_string();
                if b_id.is_empty() || seen.contains(&b_id) {
                    continue;
                }

                let Some(obj_str) = extract_enclosing_json_object(raw_text, m.start()) else {
                    continue;
                };
                let Ok(data) = serde_json::from_str::<Value>(obj_str) else {
                    continue;
                };

                let title = first_non_empty(&data, &["Title", "Title_Tam"])
                    .unwrap_or_else(|| format!("Debate_{b_id}"));
                let volume = first_non_empty(&data, &["Volume"]).unwrap_or_default();
                let date_display = first_non_empty(&data, &["Date"]).unwrap_or_default();
                let pages_spec = first_non_empty(&data, &["Pages"]).unwrap_or_default();
                let (year, date_iso) = parse_iso_date_from_id(&b_id);

                seen.insert(b_id.clone());
                books.push(BookMeta {
                    id: b_id,
                    title,
                    author: String::new(),
                    year,
                    date_iso,
                    date_display,
                    volume,
                    pages_spec,
                    acc_no: String::new(),
                    place: String::new(),
                    publisher: String::new(),
                    subjects: Vec::new(),
                });
            }
        }
    }

    books
}

/// Parses standard book metadata records from a Next.js RSC stream response.
#[allow(dead_code)]
pub fn parse_catalog_rsc(raw_text: &str) -> Vec<BookMeta> {
    parse_catalog_rsc_for(CollectionKind::Books, raw_text)
}

fn urls_from_pages_array(book_id: &str, pages: &[Value]) -> Vec<String> {
    let mut urls = Vec::new();
    for p in pages {
        let rel = match p {
            Value::Object(map) => ["l", "t", "n"]
                .iter()
                .find_map(|k| map.get(*k).and_then(|v| v.as_str())),
            Value::String(s) => Some(s.as_str()),
            _ => None,
        };
        if let Some(r) = rel {
            let clean = r.replace("files/thumb/", "files/page/");
            let clean = clean.trim_start_matches('/');
            if !clean.is_empty() {
                urls.push(format!("{CLOUDFRONT_BASE}/{book_id}/{clean}"));
            }
        }
    }
    urls
}

/// Parses CloudFront `config.js` into ordered high-resolution page image URLs (Formats A–E).
pub fn parse_config_js(book_id: &str, js_text: &str) -> Vec<String> {
    // Format A: var htmlConfig = { ... "fliphtml5_pages": [...] }
    if js_text.contains("htmlConfig")
        && let Some(start) = js_text.find('{')
        && let Some(end) = js_text.rfind('}')
        && end >= start
        && let Ok(Value::Object(obj)) = serde_json::from_str::<Value>(&js_text[start..=end])
        && let Some(Value::Array(pages)) = obj.get("fliphtml5_pages")
    {
        let urls = urls_from_pages_array(book_id, pages);
        if !urls.is_empty() {
            return urls;
        }
    }

    // Format B: var fliphtml5_pages = [...];
    if let Some(cap) = fliphtml5_var_regex().captures(js_text)
        && let Some(arr_m) = cap.get(1)
        && let Ok(Value::Array(pages)) = serde_json::from_str::<Value>(arr_m.as_str())
    {
        let urls = urls_from_pages_array(book_id, &pages);
        if !urls.is_empty() {
            return urls;
        }
    }

    // Format C: "fliphtml5_pages": [...]
    if let Some(cap) = fliphtml5_key_regex().captures(js_text)
        && let Some(arr_m) = cap.get(1)
        && let Ok(Value::Array(pages)) = serde_json::from_str::<Value>(arr_m.as_str())
    {
        let urls = urls_from_pages_array(book_id, &pages);
        if !urls.is_empty() {
            return urls;
        }
    }

    // Format D: totalPageCount fallback
    if let Some(cap) = total_pages_regex().captures(js_text)
        && let Some(m) = cap.get(1)
        && let Ok(count) = m.as_str().parse::<usize>()
        && count > 0
    {
        return (1..=count)
            .map(|i| format!("{CLOUDFRONT_BASE}/{book_id}/files/page/{i}.png"))
            .collect();
    }

    // Format E: direct page index scan fallback
    let mut max_p = 0usize;
    for cap in direct_page_regex().captures_iter(js_text) {
        if let Some(m) = cap.get(1)
            && let Ok(n) = m.as_str().parse::<usize>()
        {
            max_p = max_p.max(n);
        }
    }
    if max_p > 0 {
        return (1..=max_p)
            .map(|i| format!("{CLOUDFRONT_BASE}/{book_id}/files/page/{i}.png"))
            .collect();
    }

    Vec::new()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_catalog_rsc_handles_tamil_and_dedups() {
        let sample = r#"random{"Id_book":123,"Title_Tam":"தமிழ் {நூல்}","Author_Tam":"ஆசிரியர்","year":1920}more{"Id_book":123,"Title_Tam":"DUP"}and{"Id_book":456,"Title_Rom":"Book2","year":null}"#;
        let books = parse_catalog_rsc(sample);
        assert_eq!(books.len(), 2);
        assert_eq!(books[0].id, "123");
        assert_eq!(books[0].title, "தமிழ் {நூல்}");
        assert_eq!(books[0].author, "ஆசிரியர்");
        assert_eq!(books[0].year, "1920");
        assert_eq!(books[1].id, "456");
        assert_eq!(books[1].title, "Book2");
        assert_eq!(books[1].year, "");
    }

    #[test]
    fn test_parse_config_js_formats() {
        let fmt_a = r#"var htmlConfig = {"totalPageCount":2,"fliphtml5_pages":[{"t":"files/thumb/1.jpg"},{"l":"files/page/2.png"}]};"#;
        let urls_a = parse_config_js("99", fmt_a);
        assert_eq!(
            urls_a,
            vec![
                "https://d2pqb2rl3mcws3.cloudfront.net/99/files/page/1.jpg",
                "https://d2pqb2rl3mcws3.cloudfront.net/99/files/page/2.png",
            ]
        );

        let fmt_b = r#"var fliphtml5_pages = ["files/page/1.png"];"#;
        assert_eq!(
            parse_config_js("77", fmt_b),
            vec!["https://d2pqb2rl3mcws3.cloudfront.net/77/files/page/1.png"]
        );

        let fmt_d = r#"var meta = { totalPageCount: 2 };"#;
        assert_eq!(
            parse_config_js("55", fmt_d),
            vec![
                "https://d2pqb2rl3mcws3.cloudfront.net/55/files/page/1.png",
                "https://d2pqb2rl3mcws3.cloudfront.net/55/files/page/2.png",
            ]
        );
    }

    #[test]
    fn test_parse_colonial_and_assembly_rsc() {
        let col_sample = r#"["$","$L11","31763",{"book":{"Acc_no":"046086 L","Title_Tam":"Report on Madras 1914-15","year":1915,"Format":"Book","place_Tam":"Madras","publisher_Tam":"Government Press","Page":"136 p.","Id_book":31763}}]"#;
        let col = parse_catalog_rsc_for(CollectionKind::ColonialRecords, col_sample);
        assert_eq!(col.len(), 1);
        assert_eq!(col[0].id, "31763");
        assert_eq!(col[0].acc_no, "046086 L");
        assert_eq!(col[0].place, "Madras");
        assert_eq!(col[0].publisher, "Government Press");
        assert_eq!(
            CollectionKind::ColonialRecords.cloudfront_asset_path(&col[0].id),
            "OP/31763"
        );
        assert_eq!(
            CollectionKind::ColonialRecords.ia_identifier(48).as_deref(),
            Some("rmrl-publication-colonial-record-000048")
        );

        let asm_sample = r#"["$","$L1a",null,{"book":{"ID":"121569_19380301","Title":"Second session of the first Legislative Assembly","Volume":"Vol. 5, no. 1","Date":"1st Mar. 1938","Pages":"24-99"}}]"#;
        let asm = parse_catalog_rsc_for(CollectionKind::MadrasAssemblyDebates, asm_sample);
        assert_eq!(asm.len(), 1);
        assert_eq!(asm[0].id, "121569_19380301");
        assert_eq!(asm[0].year, "1938");
        assert_eq!(asm[0].date_iso, "1938-03-01");
        assert_eq!(asm[0].volume, "Vol. 5, no. 1");
        assert_eq!(
            CollectionKind::MadrasAssemblyDebates.cloudfront_asset_path(&asm[0].id),
            "OP/Assembly/121569_19380301"
        );
        assert_eq!(
            CollectionKind::MadrasAssemblyDebates.ia_identifier(1).as_deref(),
            Some("rmrl-publication-madras-assembly-000001")
        );
    }
}
