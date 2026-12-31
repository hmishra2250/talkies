//! Small ABI shared by the private mobile draft runtime.
use std::cell::RefCell;
use tinyasr::{Event, Files, Models, Options, Session, Word};

thread_local! {
    static MODEL: RefCell<Option<Models>> = const { RefCell::new(None) };
    static OUTPUT: RefCell<String> = const { RefCell::new(String::new()) };
}

fn output(text: String) {
    OUTPUT.with(|o| *o.borrow_mut() = text);
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn mobile_alloc(len: usize) -> *mut u8 {
    if len == 0 || len > 64 * 1024 * 1024 {
        return std::ptr::null_mut();
    }
    let layout = std::alloc::Layout::from_size_align(len, 8).unwrap();
    unsafe { std::alloc::alloc(layout) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn mobile_free(ptr: *mut u8, len: usize) {
    if !ptr.is_null() && len > 0 {
        unsafe { std::alloc::dealloc(ptr, std::alloc::Layout::from_size_align(len, 8).unwrap()) };
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn mobile_load(ptr: *const u8, len: usize) -> i32 {
    if ptr.is_null() || len == 0 {
        output("Missing speech model".into());
        return 0;
    }
    let asr = unsafe { std::slice::from_raw_parts(ptr, len) };
    match Models::load(Files {
        asr,
        vad: include_bytes!("silero_vad.onnx"),
    }) {
        Ok(model) => {
            MODEL.with(|m| *m.borrow_mut() = Some(model));
            output(String::new());
            1
        }
        Err(error) => {
            output(error.into());
            0
        }
    }
}

fn collect(events: Vec<Event>, words: &mut Vec<Word>) {
    for event in events {
        match event {
            Event::Commit(more) => words.extend(more),
            Event::Replace(replacement) => *words = replacement,
            _ => {}
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn mobile_transcribe(ptr: *const i16, len: usize, language: u32) -> i32 {
    if ptr.is_null() || len == 0 || len > 30 * 16000 {
        output("A draft segment must contain at most 30 seconds of mono 16 kHz audio".into());
        return 0;
    }
    let pcm = unsafe { std::slice::from_raw_parts(ptr, len) };
    let result = MODEL.with(|m| {
        let borrowed = m.borrow();
        let model = borrowed
            .as_ref()
            .ok_or("Speech model has not loaded".to_string())?;
        let lang = match language {
            0 => "en",
            1 => "ru",
            2 => "uk",
            _ => return Err("Unsupported draft language".into()),
        };
        let mut session = Session::new(model, lang, Options::default())?;
        let mut words = Vec::new();
        // Streaming avoids the omitted opening observed with full-context-only drafts.
        for chunk in pcm.chunks(1600) {
            let samples: Vec<f32> = chunk.iter().map(|&s| s as f32 / 32768.0).collect();
            collect(session.push(&samples), &mut words);
        }
        collect(session.finish(), &mut words);
        let mut text = String::new();
        for word in words {
            if !text.is_empty() && !word.join && !text.ends_with('\n') {
                text.push(' ');
            }
            text.push_str(&word.text);
        }
        Ok::<String, String>(text.trim().to_owned())
    });
    match result {
        Ok(text) => {
            output(text);
            1
        }
        Err(error) => {
            output(error);
            0
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn mobile_result_ptr() -> *const u8 {
    OUTPUT.with(|o| o.borrow().as_ptr())
}
#[unsafe(no_mangle)]
pub extern "C" fn mobile_result_len() -> usize {
    OUTPUT.with(|o| o.borrow().len())
}
