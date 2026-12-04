use std::collections::HashSet;
use std::sync::OnceLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const CLOUDFRONT_BASE: &str = "https://d2pqb2rl3mcws3.cloudfront.net";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BookMeta {
    pub id: String,
    pub title: String,
    pub author: String,
    pub year: String,
}

fn id_book_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""Id_book"\s*:\s*(\d+)"#).unwrap())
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

/// Parses book metadata records from a Next.js RSC stream response.
pub fn parse_catalog_rsc(raw_text: &str) -> Vec<BookMeta> {
    let mut books = Vec::new();
    let mut seen = HashSet::new();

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
        });
    }

    books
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
}
