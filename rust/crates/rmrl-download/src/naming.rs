use std::collections::HashMap;
use std::fs;
use std::path::Path;

use crate::catalog::BookMeta;

/// Sanitizes filenames for Windows/Linux while preserving Tamil Unicode characters.
pub fn sanitize_filename(name: &str, max_chars: usize) -> String {
    let mut mapped = String::with_capacity(name.len());
    for ch in name.chars() {
        match ch {
            '\\' | '/' | '*' | '?' | ':' | '"' | '<' | '>' | '|' => mapped.push('_'),
            _ => mapped.push(ch),
        }
    }
    let collapsed = mapped.split_whitespace().collect::<Vec<_>>().join(" ");
    let trimmed: String = collapsed.chars().take(max_chars).collect();
    let final_str = trimmed.trim();
    if final_str.is_empty() {
        "Untitled_Book".to_string()
    } else {
        final_str.to_string()
    }
}

/// Builds `[ID] - [Author] - [Title] ([Year]).pdf`.
pub fn build_book_filename(meta: &BookMeta) -> String {
    let mut parts = vec![meta.id.as_str()];
    if !meta.author.trim().is_empty() {
        parts.push(meta.author.trim());
    }
    parts.push(meta.title.trim());
    let mut base = parts.join(" - ");
    if !meta.year.trim().is_empty() {
        base.push_str(&format!(" ({})", meta.year.trim()));
    }
    format!("{}.pdf", sanitize_filename(&base, 160))
}

/// Scans `output_dir` for existing valid PDFs (>1000 bytes) keyed by leading book ID.
pub fn scan_existing_books(output_dir: &Path) -> HashMap<String, String> {
    let mut existing = HashMap::new();
    let Ok(entries) = fs::read_dir(output_dir) else {
        return existing;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !name.ends_with(".pdf") || name.starts_with(".tmp_") {
            continue;
        }
        let digits: String = name.chars().take_while(|c| c.is_ascii_digit()).collect();
        if digits.is_empty() {
            continue;
        }
        if let Ok(meta) = entry.metadata()
            && meta.is_file()
            && meta.len() > 1000
        {
            existing.insert(digits, name.to_string());
        }
    }
    existing
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sanitize_and_build_filename() {
        let meta = BookMeta {
            id: "1234".to_string(),
            title: "தமிழ்: நூல் / பகுதி?".to_string(),
            author: "ஆசிரியர்".to_string(),
            year: "1924".to_string(),
        };
        let fn_out = build_book_filename(&meta);
        assert_eq!(fn_out, "1234 - ஆசிரியர் - தமிழ்_ நூல் _ பகுதி_ (1924).pdf");
    }

    #[test]
    fn test_sanitize_empty_fallback() {
        assert_eq!(sanitize_filename("   ", 160), "Untitled_Book");
    }
}
