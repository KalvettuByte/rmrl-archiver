use std::collections::HashMap;
use std::fs;
use std::io::Cursor;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

use image::{ColorType, ImageDecoder, ImageFormat, ImageReader};
use lopdf::content::{Content, Operation};
use lopdf::{Document, Object, ObjectId, SaveOptions, Stream, StringFormat, dictionary};
use png::{BitDepth, ColorType as PngColorType, Decoder, DeflateCompression, Encoder, Filter, Transformations};
use serde::Serialize;

static TMP_COUNTER: AtomicU64 = AtomicU64::new(0);

/// Atomically writes bytes to `path` via a sibling temporary file and rename.
pub fn save_bytes_atomic(path: &Path, data: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("create_dir_all failed: {e}"))?;
    }
    let seq = TMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    let pid = std::process::id();
    let file_name = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("output.bin");
    let tmp_path = path.with_file_name(format!(".tmp_{pid}_{seq}_{file_name}"));
    if let Err(e) = fs::write(&tmp_path, data) {
        let _ = fs::remove_file(&tmp_path);
        return Err(format!("failed writing temp file {}: {e}", tmp_path.display()));
    }
    if let Err(e) = fs::rename(&tmp_path, path) {
        let _ = fs::remove_file(&tmp_path);
        return Err(format!("failed renaming temp file to {}: {e}", path.display()));
    }
    Ok(())
}

/// Atomically serializes `value` as pretty JSON to `path`.
pub fn save_json_atomic<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|e| format!("json serialize error: {e}"))?;
    save_bytes_atomic(path, &bytes)
}

/// Encodes a PDF `/Info` string as ASCII literal or UTF-16BE with BOM for Tamil/Unicode text.
pub fn pdf_text_string(s: &str) -> Object {
    if s.is_ascii() {
        Object::String(s.as_bytes().to_vec(), StringFormat::Literal)
    } else {
        let mut bytes = Vec::with_capacity(2 + s.len() * 2);
        bytes.extend_from_slice(&[0xFE, 0xFF]);
        for unit in s.encode_utf16() {
            bytes.extend_from_slice(&unit.to_be_bytes());
        }
        Object::String(bytes, StringFormat::Literal)
    }
}

/// Extracts concatenated `IDAT` chunk payloads from a valid PNG byte buffer.
pub fn extract_png_idat(png_bytes: &[u8]) -> Result<Vec<u8>, String> {
    const SIG: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
    if png_bytes.len() < 8 || &png_bytes[..8] != SIG {
        return Err("invalid PNG signature".to_string());
    }
    let mut pos = 8usize;
    let mut idat = Vec::new();
    while pos + 12 <= png_bytes.len() {
        let len = u32::from_be_bytes(png_bytes[pos..pos + 4].try_into().unwrap()) as usize;
        let tag = &png_bytes[pos + 4..pos + 8];
        let data_start = pos + 8;
        let data_end = data_start
            .checked_add(len)
            .ok_or_else(|| "PNG chunk length overflow".to_string())?;
        let crc_end = data_end
            .checked_add(4)
            .ok_or_else(|| "PNG chunk CRC overflow".to_string())?;
        if crc_end > png_bytes.len() {
            return Err("truncated PNG chunk".to_string());
        }
        if tag == b"IDAT" {
            idat.extend_from_slice(&png_bytes[data_start..data_end]);
        } else if tag == b"IEND" {
            break;
        }
        pos = crc_end;
    }
    if idat.is_empty() {
        return Err("PNG contained no IDAT chunks".to_string());
    }
    Ok(idat)
}

fn bit_depth_num(bd: BitDepth) -> i64 {
    match bd {
        BitDepth::One => 1,
        BitDepth::Two => 2,
        BitDepth::Four => 4,
        BitDepth::Eight => 8,
        BitDepth::Sixteen => 16,
    }
}

fn encode_png_verified(
    pixels: &[u8],
    dims: (u32, u32),
    color_type: PngColorType,
    bit_depth: BitDepth,
    palette: Option<&[u8]>,
    expected_rgb_or_l8: Option<(&[u8], u8)>,
    filter: Filter,
) -> Result<Vec<u8>, String> {
    let (width, height) = dims;
    let mut png_out = Vec::new();
    {
        let mut encoder = Encoder::new(&mut png_out, width, height);
        encoder.set_color(color_type);
        encoder.set_depth(bit_depth);
        encoder.set_deflate_compression(DeflateCompression::Level(7));
        encoder.set_filter(filter);
        if let Some(pal) = palette {
            encoder.set_palette(pal);
        }
        let mut writer = encoder
            .write_header()
            .map_err(|e| format!("PNG write_header failed: {e}"))?;
        writer
            .write_image_data(pixels)
            .map_err(|e| format!("PNG write_image_data failed: {e}"))?;
    }

    // Strict lossless verification: decode the generated PNG and verify exact pixel equality.
    let mut decoder = Decoder::new(Cursor::new(&png_out));
    decoder.set_transformations(Transformations::IDENTITY);
    let mut reader = decoder
        .read_info()
        .map_err(|e| format!("PNG verify read_info failed: {e}"))?;
    let mut decoded_buf = vec![0u8; reader.output_buffer_size().ok_or("missing PNG buffer size")?];
    let info = reader
        .next_frame(&mut decoded_buf)
        .map_err(|e| format!("PNG verify next_frame failed: {e}"))?;
    let decoded = &decoded_buf[..info.buffer_size()];
    if info.width != width || info.height != height || info.color_type != color_type || info.bit_depth != bit_depth {
        return Err("PNG verify header mismatch".to_string());
    }
    if decoded != pixels {
        return Err("PNG verify pixel mismatch".to_string());
    }
    if let Some(pal) = palette {
        let got_pal = reader
            .info()
            .palette
            .as_deref()
            .ok_or_else(|| "PNG verify missing palette".to_string())?;
        if got_pal != pal {
            return Err("PNG verify palette mismatch".to_string());
        }
    }
    if let Some((orig, orig_ch)) = expected_rgb_or_l8
        && color_type == PngColorType::Indexed
    {
        let pal = palette.ok_or("missing palette for indexed parity check")?;
        let expected_len = (width as usize) * (height as usize) * (orig_ch as usize);
        if orig.len() != expected_len {
            return Err("original pixel buffer length mismatch".to_string());
        }
        if orig_ch == 3 {
            for (idx, &p_idx) in decoded.iter().enumerate() {
                let po = (p_idx as usize) * 3;
                if po + 3 > pal.len() {
                    return Err("palette index out of range".to_string());
                }
                let oo = idx * 3;
                if pal[po..po + 3] != orig[oo..oo + 3] {
                    return Err("indexed RGB pixel mismatch".to_string());
                }
            }
        } else if orig_ch == 1 {
            for (idx, &p_idx) in decoded.iter().enumerate() {
                let po = (p_idx as usize) * 3;
                if po + 3 > pal.len() {
                    return Err("palette index out of range".to_string());
                }
                if pal[po] != orig[idx] || pal[po + 1] != orig[idx] || pal[po + 2] != orig[idx] {
                    return Err("indexed grayscale pixel mismatch".to_string());
                }
            }
        }
    }
    Ok(png_out)
}

fn best_filtered_png_idat(
    pixels: &[u8],
    dims: (u32, u32),
    color_type: PngColorType,
    bit_depth: BitDepth,
    palette: Option<&[u8]>,
    expected_rgb_or_l8: Option<(&[u8], u8)>,
) -> Option<Vec<u8>> {
    let filters: &[Filter] = if color_type == PngColorType::Indexed {
        &[Filter::NoFilter, Filter::Adaptive]
    } else {
        &[Filter::Adaptive]
    };
    let mut best: Option<Vec<u8>> = None;
    for &filter in filters {
        if let Ok(png_bytes) = encode_png_verified(
            pixels,
            dims,
            color_type,
            bit_depth,
            palette,
            expected_rgb_or_l8,
            filter,
        ) && let Ok(idat) = extract_png_idat(&png_bytes)
            && best.as_ref().is_none_or(|b| idat.len() < b.len())
        {
            best = Some(idat);
        }
    }
    best
}

fn make_flate_image_stream(
    idat: Vec<u8>,
    width: u32,
    height: u32,
    colors: i64,
    bpc: i64,
    color_space: Object,
) -> Stream {
    let decode_parms = dictionary! {
        "Predictor" => 15,
        "Colors" => colors,
        "BitsPerComponent" => bpc,
        "Columns" => width as i64,
    };
    let dict = dictionary! {
        "Type" => "XObject",
        "Subtype" => "Image",
        "Width" => width as i64,
        "Height" => height as i64,
        "BitsPerComponent" => bpc,
        "ColorSpace" => color_space,
        "Filter" => "FlateDecode",
        "DecodeParms" => decode_parms,
    };
    let mut stream = Stream::new(dict, idat);
    stream.allows_compression = false;
    stream
}

/// Wraps a raw JPEG or PNG page scan into a lossless PDF Image XObject stream.
pub fn image_bytes_to_pdf_xobject(raw_img: &[u8]) -> Result<(Stream, u32, u32), String> {
    let format = image::guess_format(raw_img).map_err(|e| format!("unknown image format: {e}"))?;
    match format {
        ImageFormat::Jpeg => {
            let reader = ImageReader::new(Cursor::new(raw_img))
                .with_guessed_format()
                .map_err(|e| format!("jpeg reader failed: {e}"))?;
            let decoder = reader
                .into_decoder()
                .map_err(|e| format!("jpeg decoder failed: {e}"))?;
            let (width, height) = decoder.dimensions();
            let color_space = match decoder.color_type() {
                ColorType::L8 => Object::Name(b"DeviceGray".to_vec()),
                ColorType::Rgb8 => Object::Name(b"DeviceRGB".to_vec()),
                other => return Err(format!("unsupported JPEG color type: {other:?}")),
            };
            let dict = dictionary! {
                "Type" => "XObject",
                "Subtype" => "Image",
                "Width" => width as i64,
                "Height" => height as i64,
                "BitsPerComponent" => 8,
                "ColorSpace" => color_space,
                "Filter" => "DCTDecode",
            };
            let mut stream = Stream::new(dict, raw_img.to_vec());
            stream.allows_compression = false;
            Ok((stream, width, height))
        }
        ImageFormat::Png => {
            let mut decoder = Decoder::new(Cursor::new(raw_img));
            decoder.set_transformations(Transformations::IDENTITY);
            let mut reader = decoder
                .read_info()
                .map_err(|e| format!("png read_info failed: {e}"))?;
            let buf_size = reader.output_buffer_size().ok_or("PNG buffer size missing")?;
            let mut buf = vec![0u8; buf_size];
            let info = reader
                .next_frame(&mut buf)
                .map_err(|e| format!("png decode failed: {e}"))?;
            let pixels = &buf[..info.buffer_size()];
            let png_info = reader.info();

            // Direct lossless IDAT pass-through when non-interlaced, opaque, and standard PDF color model.
            if !png_info.interlaced
                && png_info.trns.is_none()
                && matches!(info.bit_depth, BitDepth::One | BitDepth::Two | BitDepth::Four | BitDepth::Eight)
            {
                match info.color_type {
                    PngColorType::Grayscale => {
                        let idat = extract_png_idat(raw_img)?;
                        let stream = make_flate_image_stream(
                            idat,
                            info.width,
                            info.height,
                            1,
                            bit_depth_num(info.bit_depth),
                            Object::Name(b"DeviceGray".to_vec()),
                        );
                        return Ok((stream, info.width, info.height));
                    }
                    PngColorType::Rgb => {
                        let idat = extract_png_idat(raw_img)?;
                        let stream = make_flate_image_stream(
                            idat,
                            info.width,
                            info.height,
                            3,
                            bit_depth_num(info.bit_depth),
                            Object::Name(b"DeviceRGB".to_vec()),
                        );
                        return Ok((stream, info.width, info.height));
                    }
                    PngColorType::Indexed => {
                        if let Some(pal) = png_info.palette.as_deref()
                            && !pal.is_empty()
                            && pal.len() % 3 == 0
                        {
                            let max_idx = (pal.len() / 3 - 1) as i64;
                            let cs = Object::Array(vec![
                                Object::Name(b"Indexed".to_vec()),
                                Object::Name(b"DeviceRGB".to_vec()),
                                Object::Integer(max_idx),
                                Object::String(pal.to_vec(), StringFormat::Literal),
                            ]);
                            let idat = extract_png_idat(raw_img)?;
                            let stream = make_flate_image_stream(
                                idat,
                                info.width,
                                info.height,
                                1,
                                bit_depth_num(info.bit_depth),
                                cs,
                            );
                            return Ok((stream, info.width, info.height));
                        }
                    }
                    _ => {}
                }
            }

            // Fallback for interlaced PNGs, 16-bit, or opaque RGBA/GrayscaleAlpha.
            let (out_pixels, out_ct, out_colors, out_cs) = match info.color_type {
                PngColorType::Grayscale => (
                    pixels.to_vec(),
                    PngColorType::Grayscale,
                    1,
                    Object::Name(b"DeviceGray".to_vec()),
                ),
                PngColorType::Rgb => (
                    pixels.to_vec(),
                    PngColorType::Rgb,
                    3,
                    Object::Name(b"DeviceRGB".to_vec()),
                ),
                PngColorType::Indexed => {
                    let pal = png_info
                        .palette
                        .as_deref()
                        .ok_or_else(|| "indexed PNG missing palette".to_string())?;
                    let max_idx = (pal.len() / 3).saturating_sub(1) as i64;
                    let cs = Object::Array(vec![
                        Object::Name(b"Indexed".to_vec()),
                        Object::Name(b"DeviceRGB".to_vec()),
                        Object::Integer(max_idx),
                        Object::String(pal.to_vec(), StringFormat::Literal),
                    ]);
                    let re_png = encode_png_verified(
                        pixels,
                        (info.width, info.height),
                        PngColorType::Indexed,
                        info.bit_depth,
                        Some(pal),
                        None,
                        Filter::Adaptive,
                    )?;
                    let idat = extract_png_idat(&re_png)?;
                    let stream = make_flate_image_stream(
                        idat,
                        info.width,
                        info.height,
                        1,
                        bit_depth_num(info.bit_depth),
                        cs,
                    );
                    return Ok((stream, info.width, info.height));
                }
                PngColorType::Rgba => {
                    if info.bit_depth != BitDepth::Eight {
                        return Err("unsupported 16-bit RGBA PNG".to_string());
                    }
                    let mut rgb = Vec::with_capacity((pixels.len() / 4) * 3);
                    for px in pixels.as_chunks::<4>().0 {
                        if px[3] != 255 {
                            return Err("PNG has non-opaque alpha channel; refusing lossy alpha drop".to_string());
                        }
                        rgb.extend_from_slice(&px[..3]);
                    }
                    (rgb, PngColorType::Rgb, 3, Object::Name(b"DeviceRGB".to_vec()))
                }
                PngColorType::GrayscaleAlpha => {
                    if info.bit_depth != BitDepth::Eight {
                        return Err("unsupported 16-bit GrayscaleAlpha PNG".to_string());
                    }
                    let mut l8 = Vec::with_capacity(pixels.len() / 2);
                    for px in pixels.as_chunks::<2>().0 {
                        if px[1] != 255 {
                            return Err("PNG has non-opaque alpha channel; refusing lossy alpha drop".to_string());
                        }
                        l8.push(px[0]);
                    }
                    (l8, PngColorType::Grayscale, 1, Object::Name(b"DeviceGray".to_vec()))
                }
            };

            let re_png = encode_png_verified(
                &out_pixels,
                (info.width, info.height),
                out_ct,
                info.bit_depth,
                None,
                None,
                Filter::Adaptive,
            )?;
            let idat = extract_png_idat(&re_png)?;
            let stream = make_flate_image_stream(
                idat,
                info.width,
                info.height,
                out_colors,
                bit_depth_num(info.bit_depth),
                out_cs,
            );
            Ok((stream, info.width, info.height))
        }
        other => Err(format!("unsupported image format: {other:?}")),
    }
}

/// Assembles an ordered slice of raw JPEG/PNG page buffers into a lossless PDF 1.5 document.
pub fn build_pdf_from_images(
    images: &[Vec<u8>],
    title: &str,
    author: Option<&str>,
    producer: &str,
) -> Result<Vec<u8>, String> {
    if images.is_empty() {
        return Err("cannot build PDF from 0 images".to_string());
    }
    let mut doc = Document::with_version("1.5");
    let pages_id = doc.new_object_id();
    let mut page_ids = Vec::with_capacity(images.len());

    for (idx, img_bytes) in images.iter().enumerate() {
        let (img_stream, width, height) = image_bytes_to_pdf_xobject(img_bytes)
            .map_err(|e| format!("page {}: {e}", idx + 1))?;
        let img_id = doc.add_object(img_stream);
        let img_name = format!("Im{}", idx + 1);

        let content = Content {
            operations: vec![
                Operation::new("q", vec![]),
                Operation::new(
                    "cm",
                    vec![
                        (width as i64).into(),
                        0.into(),
                        0.into(),
                        (height as i64).into(),
                        0.into(),
                        0.into(),
                    ],
                ),
                Operation::new("Do", vec![Object::Name(img_name.as_bytes().to_vec())]),
                Operation::new("Q", vec![]),
            ],
        };
        let encoded_content = content
            .encode()
            .map_err(|e| format!("content encode failed: {e}"))?;
        let mut content_stream = Stream::new(dictionary! {}, encoded_content);
        let _ = content_stream.compress();
        let content_id = doc.add_object(content_stream);

        let resources = dictionary! {
            "XObject" => dictionary! {
                img_name => img_id,
            },
        };
        let page_id = doc.add_object(dictionary! {
            "Type" => "Page",
            "Parent" => pages_id,
            "Contents" => content_id,
            "Resources" => resources,
            "MediaBox" => vec![0.into(), 0.into(), (width as i64).into(), (height as i64).into()],
        });
        page_ids.push(page_id);
    }

    let pages_dict = dictionary! {
        "Type" => "Pages",
        "Count" => page_ids.len() as i64,
        "Kids" => page_ids.into_iter().map(Object::Reference).collect::<Vec<_>>(),
    };
    doc.objects.insert(pages_id, Object::Dictionary(pages_dict));

    let catalog_id = doc.add_object(dictionary! {
        "Type" => "Catalog",
        "Pages" => pages_id,
    });
    doc.trailer.set("Root", catalog_id);

    let mut info_dict = dictionary! {
        "Title" => pdf_text_string(title),
        "Producer" => pdf_text_string(producer),
    };
    if let Some(a) = author
        && !a.trim().is_empty()
    {
        info_dict.set("Author", pdf_text_string(a.trim()));
    }
    let info_id = doc.add_object(info_dict);
    doc.trailer.set("Info", info_id);

    let mut out = Vec::new();
    let opts = SaveOptions::builder()
        .use_object_streams(true)
        .use_xref_streams(true)
        .build();
    doc.save_with_options(&mut out, opts)
        .map_err(|e| format!("PDF save_with_options failed: {e}"))?;
    Ok(out)
}

/// Verifies an in-memory PDF opens cleanly and matches the expected page count.
pub fn verify_pdf_mem(pdf_bytes: &[u8], expected_pages: usize) -> Result<(), String> {
    let doc = Document::load_mem(pdf_bytes).map_err(|e| format!("verify load_mem failed: {e}"))?;
    if doc.get_pages().len() != expected_pages {
        return Err(format!(
            "assembled page count mismatch: expected {expected_pages}, got {}",
            doc.get_pages().len()
        ));
    }
    Ok(())
}

#[derive(Debug, Clone)]
pub struct PdfOptimizeReport {
    pub output_bytes: Vec<u8>,
    pub orig_size: usize,
    pub new_size: usize,
    pub pages_processed: usize,
    pub images_checked: usize,
    pub images_optimized: usize,
    pub kept_original: bool,
}

enum ColorSpec {
    Gray8,
    Rgb8,
    IndexedRgb8(Vec<u8>),
    Bilevel1,
}

fn resolve_color_spec(doc: &Document, cs_obj: &Object, bpc: i64) -> Option<ColorSpec> {
    let resolved = match cs_obj {
        Object::Reference(id) => doc.get_object(*id).ok()?,
        other => other,
    };
    match resolved {
        Object::Name(n) if n == b"DeviceGray" => match bpc {
            1 => Some(ColorSpec::Bilevel1),
            8 => Some(ColorSpec::Gray8),
            _ => None,
        },
        Object::Name(n) if n == b"DeviceRGB" => match bpc {
            8 => Some(ColorSpec::Rgb8),
            _ => None,
        },
        Object::Array(arr) if arr.len() >= 4 && bpc == 8 => {
            let kind = arr[0].as_name().ok()?;
            let base = arr[1].as_name().ok()?;
            if kind != b"Indexed" || base != b"DeviceRGB" {
                return None;
            }
            let hival = arr[2].as_i64().ok()?;
            if !(0..=255).contains(&hival) {
                return None;
            }
            let pal_obj = match &arr[3] {
                Object::Reference(id) => doc.get_object(*id).ok()?,
                other => other,
            };
            let pal_bytes = match pal_obj {
                Object::String(b, _) => b.clone(),
                Object::Stream(st) => st.decompressed_content().ok()?,
                _ => return None,
            };
            let needed = ((hival as usize) + 1) * 3;
            if pal_bytes.len() < needed {
                return None;
            }
            Some(ColorSpec::IndexedRgb8(pal_bytes[..needed].to_vec()))
        }
        _ => None,
    }
}

fn optimize_rgb8_or_gray8_candidate(
    pixels: &[u8],
    width: u32,
    height: u32,
    channels: u8,
    orig_stream_len: usize,
) -> Option<Stream> {
    let best_cost = orig_stream_len;

    // 1. If Gray8 with < 256 unique shades, pack sorted sparse shades into dense Indexed indices.
    if channels == 1 {
        let mut used = [false; 256];
        for &p in pixels {
            used[p as usize] = true;
        }
        let mut lut = [0u8; 256];
        let mut palette = Vec::with_capacity(256 * 3);
        let mut unique = 0usize;
        for (val, &present) in used.iter().enumerate() {
            if present {
                lut[val] = unique as u8;
                let v = val as u8;
                palette.extend_from_slice(&[v, v, v]);
                unique += 1;
            }
        }
        if unique > 0 && unique < 256 {
            let indices: Vec<u8> = pixels.iter().map(|&p| lut[p as usize]).collect();
            if let Some(idat) = best_filtered_png_idat(
                &indices,
                (width, height),
                PngColorType::Indexed,
                BitDepth::Eight,
                Some(&palette),
                Some((pixels, 1)),
            ) {
                let total_cost = idat.len() + palette.len() + 32;
                if total_cost < best_cost {
                    let max_idx = (unique - 1) as i64;
                    let cs = Object::Array(vec![
                        Object::Name(b"Indexed".to_vec()),
                        Object::Name(b"DeviceRGB".to_vec()),
                        Object::Integer(max_idx),
                        Object::String(palette, StringFormat::Literal),
                    ]);
                    return Some(make_flate_image_stream(idat, width, height, 1, 8, cs));
                }
            }
        }
    }

    // 2. If RGB8 and <= 256 unique RGB colors, try exact Indexed palette remapping.
    if channels == 3 {
        let mut color_map: HashMap<[u8; 3], u8> = HashMap::with_capacity(256);
        let mut palette: Vec<u8> = Vec::with_capacity(256 * 3);
        let mut indices: Vec<u8> = Vec::with_capacity((width as usize) * (height as usize));
        let mut overflow = false;

        for px in pixels.as_chunks::<3>().0 {
            let rgb = [px[0], px[1], px[2]];
            if let Some(&idx) = color_map.get(&rgb) {
                indices.push(idx);
            } else {
                let next_idx = color_map.len();
                if next_idx >= 256 {
                    overflow = true;
                    break;
                }
                let idx_u8 = next_idx as u8;
                color_map.insert(rgb, idx_u8);
                palette.extend_from_slice(&rgb);
                indices.push(idx_u8);
            }
        }

        if !overflow
            && !palette.is_empty()
            && let Some(idat) = best_filtered_png_idat(
                &indices,
                (width, height),
                PngColorType::Indexed,
                BitDepth::Eight,
                Some(&palette),
                Some((pixels, 3)),
            )
        {
            let total_cost = idat.len() + palette.len() + 32;
            if total_cost < best_cost {
                let max_idx = (palette.len() / 3 - 1) as i64;
                let cs = Object::Array(vec![
                    Object::Name(b"Indexed".to_vec()),
                    Object::Name(b"DeviceRGB".to_vec()),
                    Object::Integer(max_idx),
                    Object::String(palette, StringFormat::Literal),
                ]);
                return Some(make_flate_image_stream(idat, width, height, 1, 8, cs));
            }
        }
    }

    // 3. Fallback: direct Grayscale / RGB PNG Predictor 15.
    let (ct, cs_name) = if channels == 1 {
        (PngColorType::Grayscale, b"DeviceGray".to_vec())
    } else {
        (PngColorType::Rgb, b"DeviceRGB".to_vec())
    };

    best_filtered_png_idat(pixels, (width, height), ct, BitDepth::Eight, None, None)
        .filter(|idat| idat.len() < best_cost)
        .map(|idat| {
            make_flate_image_stream(
                idat,
                width,
                height,
                i64::from(channels),
                8,
                Object::Name(cs_name),
            )
        })
}

fn try_optimize_xobject_stream(doc: &Document, stream: &Stream) -> Option<Stream> {
    if stream.dict.get(b"Subtype").ok()?.as_name().ok()? != b"Image" {
        return None;
    }
    if stream.dict.get(b"ImageMask").and_then(Object::as_bool).unwrap_or(false) {
        return None;
    }
    if stream.dict.has(b"SMask") || stream.dict.has(b"Mask") {
        return None;
    }

    let width = u32::try_from(stream.dict.get(b"Width").ok()?.as_i64().ok()?).ok()?;
    let height = u32::try_from(stream.dict.get(b"Height").ok()?.as_i64().ok()?).ok()?;
    if width == 0 || height == 0 {
        return None;
    }
    let bpc = stream.dict.get(b"BitsPerComponent").ok()?.as_i64().ok()?;
    let cs_obj = stream.dict.get(b"ColorSpace").ok()?;
    let color_spec = resolve_color_spec(doc, cs_obj, bpc)?;
    let orig_stream_len = stream.content.len();
    let filters = stream.filters().unwrap_or_default();

    // Handle JPEG streams read-only: only replace if lossless PNG is strictly smaller.
    if filters.len() == 1 && filters[0] == b"DCTDecode" {
        let dyn_img = image::load_from_memory_with_format(&stream.content, ImageFormat::Jpeg).ok()?;
        let (pixels, ch) = match dyn_img.color() {
            ColorType::L8 => (dyn_img.into_bytes(), 1u8),
            ColorType::Rgb8 => (dyn_img.into_bytes(), 3u8),
            _ => return None,
        };
        return optimize_rgb8_or_gray8_candidate(&pixels, width, height, ch, orig_stream_len);
    }

    // Handle uncompressed or FlateDecode streams (including Predictor 10..15).
    if !filters.is_empty() && !(filters.len() == 1 && filters[0] == b"FlateDecode") {
        return None;
    }

    let raw_pixels = stream.decompressed_content().ok()?;
    match color_spec {
        ColorSpec::Bilevel1 => {
            let row_bytes = (width as usize).div_ceil(8);
            if raw_pixels.len() != row_bytes * (height as usize) {
                return None;
            }
            best_filtered_png_idat(
                &raw_pixels,
                (width, height),
                PngColorType::Grayscale,
                BitDepth::One,
                None,
                None,
            )
            .filter(|idat| idat.len() < orig_stream_len)
            .map(|idat| {
                make_flate_image_stream(
                    idat,
                    width,
                    height,
                    1,
                    1,
                    Object::Name(b"DeviceGray".to_vec()),
                )
            })
        }
        ColorSpec::Gray8 => {
            if raw_pixels.len() != (width as usize) * (height as usize) {
                return None;
            }
            optimize_rgb8_or_gray8_candidate(&raw_pixels, width, height, 1, orig_stream_len)
        }
        ColorSpec::Rgb8 => {
            if raw_pixels.len() != (width as usize) * (height as usize) * 3 {
                return None;
            }
            optimize_rgb8_or_gray8_candidate(&raw_pixels, width, height, 3, orig_stream_len)
        }
        ColorSpec::IndexedRgb8(pal) => {
            if raw_pixels.len() != (width as usize) * (height as usize) {
                return None;
            }
            best_filtered_png_idat(
                &raw_pixels,
                (width, height),
                PngColorType::Indexed,
                BitDepth::Eight,
                Some(&pal),
                None,
            )
            .filter(|idat| idat.len() < orig_stream_len)
            .map(|idat| {
                let max_idx = (pal.len() / 3 - 1) as i64;
                let cs = Object::Array(vec![
                    Object::Name(b"Indexed".to_vec()),
                    Object::Name(b"DeviceRGB".to_vec()),
                    Object::Integer(max_idx),
                    Object::String(pal, StringFormat::Literal),
                ]);
                make_flate_image_stream(idat, width, height, 1, 8, cs)
            })
        }
    }
}

fn collect_image_xobject_ids(doc: &Document) -> Vec<ObjectId> {
    let mut seen = std::collections::HashSet::new();
    let mut ids = Vec::new();
    for &page_id in doc.get_pages().values() {
        let Ok(page_dict) = doc.get_dictionary(page_id) else {
            continue;
        };
        let Ok(res_obj) = page_dict.get(b"Resources") else {
            continue;
        };
        let res_dict = match res_obj {
            Object::Reference(id) => match doc.get_dictionary(*id) {
                Ok(d) => d,
                Err(_) => continue,
            },
            Object::Dictionary(d) => d,
            _ => continue,
        };
        let Ok(xobj_entry) = res_dict.get(b"XObject") else {
            continue;
        };
        let xobj_dict = match xobj_entry {
            Object::Reference(id) => match doc.get_dictionary(*id) {
                Ok(d) => d,
                Err(_) => continue,
            },
            Object::Dictionary(d) => d,
            _ => continue,
        };
        for (_, val) in xobj_dict.iter() {
            if let Ok(id) = val.as_reference()
                && seen.insert(id)
            {
                ids.push(id);
            }
        }
    }
    ids
}

/// Losslessly optimizes all eligible image streams and PDF structure in `raw_pdf`.
/// Guarantees byte-for-byte pixel equality and keeps `raw_pdf` untouched if size does not shrink.
pub fn optimize_pdf_lossless(raw_pdf: &[u8], dry_run: bool) -> Result<PdfOptimizeReport, String> {
    let orig_size = raw_pdf.len();
    let mut doc = Document::load_mem(raw_pdf).map_err(|e| format!("failed to parse PDF: {e}"))?;
    let pages_processed = doc.get_pages().len();
    if pages_processed == 0 {
        return Err("PDF has 0 pages".to_string());
    }

    let xobj_ids = collect_image_xobject_ids(&doc);
    let mut images_checked = 0usize;
    let mut images_optimized = 0usize;

    for id in xobj_ids {
        let replacement = {
            let Ok(Object::Stream(stream)) = doc.get_object(id) else {
                continue;
            };
            if stream
                .dict
                .get(b"Subtype")
                .ok()
                .and_then(|o| o.as_name().ok())
                != Some(b"Image")
            {
                continue;
            }
            images_checked += 1;
            try_optimize_xobject_stream(&doc, stream)
        };

        if let Some(new_stream) = replacement {
            images_optimized += 1;
            if !dry_run {
                doc.objects.insert(id, Object::Stream(new_stream));
            }
        }
    }

    if dry_run {
        return Ok(PdfOptimizeReport {
            output_bytes: Vec::new(),
            orig_size,
            new_size: orig_size,
            pages_processed,
            images_checked,
            images_optimized,
            kept_original: false,
        });
    }

    let mut out_bytes = Vec::new();
    let opts = SaveOptions::builder()
        .use_object_streams(true)
        .use_xref_streams(true)
        .build();
    doc.save_with_options(&mut out_bytes, opts)
        .map_err(|e| format!("failed to save optimized PDF: {e}"))?;

    // Strict non-bloat & integrity verification.
    if out_bytes.len() >= orig_size {
        return Ok(PdfOptimizeReport {
            output_bytes: raw_pdf.to_vec(),
            orig_size,
            new_size: orig_size,
            pages_processed,
            images_checked,
            images_optimized: 0,
            kept_original: true,
        });
    }

    let reloaded = Document::load_mem(&out_bytes)
        .map_err(|e| format!("post-optimization PDF reload check failed: {e}"))?;
    if reloaded.get_pages().len() != pages_processed {
        return Err("post-optimization page count mismatch".to_string());
    }

    let new_size = out_bytes.len();
    Ok(PdfOptimizeReport {
        output_bytes: out_bytes,
        orig_size,
        new_size,
        pages_processed,
        images_checked,
        images_optimized,
        kept_original: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_test_png(width: u32, height: u32, ct: PngColorType, pixels: &[u8]) -> Vec<u8> {
        let mut buf = Vec::new();
        let mut enc = Encoder::new(&mut buf, width, height);
        enc.set_color(ct);
        enc.set_depth(BitDepth::Eight);
        enc.set_compression(png::Compression::Fastest);
        enc.set_filter(Filter::NoFilter);
        let mut w = enc.write_header().unwrap();
        w.write_image_data(pixels).unwrap();
        drop(w);
        buf
    }

    #[test]
    fn test_rgb_palette_remap_and_lossless_verify() {
        // 64x64 RGB image with only 3 distinct colors, uncompressed filter so palette+High shrinks it.
        let w = 64u32;
        let h = 64u32;
        let mut rgb = Vec::with_capacity((w * h * 3) as usize);
        for y in 0..h {
            for x in 0..w {
                let c = match (x + y) % 3 {
                    0 => [240u8, 235, 220],
                    1 => [25, 20, 18],
                    _ => [140, 45, 30],
                };
                rgb.extend_from_slice(&c);
            }
        }
        let png = make_test_png(w, h, PngColorType::Rgb, &rgb);
        let pdf = build_pdf_from_images(&[png], "தமிழ் நூல்", Some("ஆசிரியர்"), "test").unwrap();
        let report = optimize_pdf_lossless(&pdf, false).unwrap();
        assert_eq!(report.pages_processed, 1);
        assert_eq!(report.images_checked, 1);
        assert!(report.new_size <= report.orig_size);

        // Verify optimized PDF decodes cleanly and preserves exact RGB pixels.
        let doc = Document::load_mem(&report.output_bytes).unwrap();
        assert_eq!(doc.get_pages().len(), 1);
        let ids = collect_image_xobject_ids(&doc);
        assert_eq!(ids.len(), 1);
        let Object::Stream(st) = doc.get_object(ids[0]).unwrap() else {
            panic!("expected image stream");
        };
        let dec = st.decompressed_content().unwrap();
        let cs = resolve_color_spec(&doc, st.dict.get(b"ColorSpace").unwrap(), 8).unwrap();
        match cs {
            ColorSpec::IndexedRgb8(pal) => {
                assert_eq!(pal.len(), 9);
                for (i, &idx) in dec.iter().enumerate() {
                    let po = (idx as usize) * 3;
                    assert_eq!(&pal[po..po + 3], &rgb[i * 3..i * 3 + 3]);
                }
            }
            ColorSpec::Rgb8 => assert_eq!(dec, rgb),
            _ => panic!("unexpected color spec"),
        }
    }

    #[test]
    fn test_grayscale_lossless_roundtrip() {
        let w = 48u32;
        let h = 48u32;
        let gray: Vec<u8> = (0..(w * h)).map(|i| ((i * 7) % 256) as u8).collect();
        let png = make_test_png(w, h, PngColorType::Grayscale, &gray);
        let pdf = build_pdf_from_images(&[png], "Ascii Title", None, "test").unwrap();
        let report = optimize_pdf_lossless(&pdf, false).unwrap();
        assert_eq!(report.pages_processed, 1);
        let doc = Document::load_mem(&report.output_bytes).unwrap();
        let ids = collect_image_xobject_ids(&doc);
        let Object::Stream(st) = doc.get_object(ids[0]).unwrap() else {
            panic!("expected image stream");
        };
        assert_eq!(st.decompressed_content().unwrap(), gray);
    }

    #[test]
    fn test_pdf_text_string_utf16be_for_tamil() {
        let Object::String(bytes, _) = pdf_text_string("தமிழ்") else {
            panic!("expected string");
        };
        assert_eq!(&bytes[..2], &[0xFE, 0xFF]);
    }
}
