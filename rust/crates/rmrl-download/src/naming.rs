use std::collections::HashMap;
use std::fs;
use std::path::Path;

use crate::catalog::{BookMeta, CollectionKind};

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

/// Builds a sanitized PDF filename for the requested collection, always starting with RMRL's item ID.
pub fn build_filename_for(collection: CollectionKind, meta: &BookMeta) -> String {
    let mut parts = vec![meta.id.as_str()];
    match collection {
        CollectionKind::Books => {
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
        CollectionKind::ColonialRecords => {
            parts.push(meta.title.trim());
            let mut base = parts.join(" - ");
            if !meta.year.trim().is_empty() {
                base.push_str(&format!(" ({})", meta.year.trim()));
            }
            format!("{}.pdf", sanitize_filename(&base, 160))
        }
        CollectionKind::MadrasAssemblyDebates => {
            if !meta.volume.trim().is_empty() {
                parts.push(meta.volume.trim());
            }
            parts.push(meta.title.trim());
            let base = parts.join(" - ");
            format!("{}.pdf", sanitize_filename(&base, 160))
        }
        CollectionKind::Periodicals => {
            let mut segs = vec![format!("RMRL_Periodical_{}", meta.id.trim())];
            segs.push(meta.title.trim().to_string());
            if !meta.volume.trim().is_empty() {
                segs.push(meta.volume.trim().to_string());
            }
            if !meta.date_display.trim().is_empty() {
                segs.push(meta.date_display.trim().to_string());
            } else if !meta.year.trim().is_empty() {
                segs.push(meta.year.trim().to_string());
            }
            let base = segs.join(" - ");
            format!("{}.pdf", sanitize_filename(&base, 160))
        }
    }
}

/// Builds the Archive.org Display Title for a Periodical issue:
/// `RMRL_Periodical_<Tamil> (<English>) - <Vol> - <Date>`.
pub fn build_periodical_display_title(meta: &BookMeta) -> String {
    let mut segs = vec![format!("RMRL_Periodical_{}", meta.title.trim())];
    if !meta.volume.trim().is_empty() {
        segs.push(meta.volume.trim().to_string());
    }
    if !meta.date_display.trim().is_empty() {
        segs.push(meta.date_display.trim().to_string());
    } else if !meta.year.trim().is_empty() {
        segs.push(meta.year.trim().to_string());
    }
    segs.join(" - ")
}

/// Truncates a `.pdf` filename on a UTF-8 char boundary so its S3 key fits within `max_bytes`.
pub fn make_safe_s3_key(filename: &str, max_bytes: usize) -> String {
    if filename.len() <= max_bytes {
        return filename.to_string();
    }
    let stem = filename.strip_suffix(".pdf").unwrap_or(filename);
    let suffix = ".pdf";
    let avail = max_bytes.saturating_sub(suffix.len());
    let mut end = avail.min(stem.len());
    while end > 0 && !stem.is_char_boundary(end) {
        end -= 1;
    }
    let trimmed = stem[..end].trim_end();
    format!("{trimmed}{suffix}")
}

/// Builds `[ID] - [Author] - [Title] ([Year]).pdf`.
#[allow(dead_code)]
pub fn build_book_filename(meta: &BookMeta) -> String {
    build_filename_for(CollectionKind::Books, meta)
}

/// Extracts a leading item ID prefix (numeric or composite such as `121569_19380301`) from a PDF filename.
fn leading_item_id(filename: &str) -> Option<String> {
    let raw_head = filename.split(" - ").next()?.trim();
    let head = raw_head.strip_prefix("RMRL_Periodical_").unwrap_or(raw_head);
    if !head.is_empty()
        && head.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
        && head.chars().any(|c| c.is_ascii_digit())
    {
        return Some(head.to_string());
    }
    None
}

/// Scans `output_dir` for existing valid PDFs (>1000 bytes) keyed by leading item ID.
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
        let Some(item_id) = leading_item_id(name) else {
            continue;
        };
        if let Ok(meta) = entry.metadata()
            && meta.is_file()
            && meta.len() > 1000
        {
            existing.insert(item_id, name.to_string());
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
            ..Default::default()
        };
        let fn_out = build_book_filename(&meta);
        assert_eq!(fn_out, "1234 - ஆசிரியர் - தமிழ்_ நூல் _ பகுதி_ (1924).pdf");
    }

    #[test]
    fn test_official_publication_filenames_and_id_scan() {
        let col = BookMeta {
            id: "31763".to_string(),
            title: "Report on the administration of the Madras Presidency during the year 1914-15".to_string(),
            year: "1915".to_string(),
            ..Default::default()
        };
        let col_name = build_filename_for(CollectionKind::ColonialRecords, &col);
        assert_eq!(
            col_name,
            "31763 - Report on the administration of the Madras Presidency during the year 1914-15 (1915).pdf"
        );
        assert_eq!(leading_item_id(&col_name).as_deref(), Some("31763"));

        let deb = BookMeta {
            id: "121569_19380301".to_string(),
            title: "Second session of the first Legislative Assembly under the Government of India Act, 1935".to_string(),
            volume: "Vol. 5, no. 1".to_string(),
            ..Default::default()
        };
        let deb_name = build_filename_for(CollectionKind::MadrasAssemblyDebates, &deb);
        assert_eq!(
            deb_name,
            "121569_19380301 - Vol. 5, no. 1 - Second session of the first Legislative Assembly under the Government of India Act, 1935.pdf"
        );
        assert_eq!(leading_item_id(&deb_name).as_deref(), Some("121569_19380301"));
    }

    #[test]
    fn test_sanitize_empty_fallback() {
        assert_eq!(sanitize_filename("   ", 160), "Untitled_Book");
    }
}
