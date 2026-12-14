#include "aura_whisper_bridge.h"

#include "whisper.h"

#include <algorithm>
#include <cstdint>
#include <string>
#include <vector>

struct aura_whisper_handle {
    whisper_context * context = nullptr;
    int n_threads = 1;
    std::vector<float> samples;
    size_t last_processed = 0;
    // Live previews use a shorter context to reduce the time spent in whisper_full.
    // Finalization still transcribes the complete accumulated recording below.
    size_t live_window_samples = 3 * 16000 / 2;
    size_t hop_samples = 8000;
    // Words Whisper should expect, given by Aura (its initial prompt). Empty: none.
    std::string prompt;
};

static std::string transcript(whisper_context * context) {
    std::string result;
    const int segments = whisper_full_n_segments(context);
    for (int i = 0; i < segments; ++i) {
        const char * part = whisper_full_get_segment_text(context, i);
        if (part == nullptr || *part == '\0') {
            continue;
        }
        if (!result.empty()) {
            result.push_back(' ');
        }
        result.append(part);
    }
    return result;
}

extern "C" aura_whisper_handle * aura_whisper_create(const char * model_path, int n_threads) {
    if (model_path == nullptr || *model_path == '\0') {
        return nullptr;
    }

    auto * handle = new aura_whisper_handle();
    handle->n_threads = std::max(1, n_threads);

    whisper_context_params params = whisper_context_default_params();
    // Aura's primary model already occupies the Metal device. Keeping Whisper on Metal
    // makes ggml abort during model initialization when the medium model requests another
    // private buffer, so the native speech path uses the CPU/Accelerate backend instead.
    params.use_gpu = false;
    params.flash_attn = true;
    handle->context = whisper_init_from_file_with_params(model_path, params);
    if (handle->context == nullptr) {
        delete handle;
        return nullptr;
    }
    return handle;
}

extern "C" void aura_whisper_destroy(aura_whisper_handle * handle) {
    if (handle == nullptr) {
        return;
    }
    if (handle->context != nullptr) {
        whisper_free(handle->context);
    }
    delete handle;
}

extern "C" void aura_whisper_reset(aura_whisper_handle * handle) {
    if (handle == nullptr) {
        return;
    }
    handle->samples.clear();
    handle->last_processed = 0;
}

extern "C" void aura_whisper_set_prompt(aura_whisper_handle * handle, const char * prompt) {
    if (handle == nullptr) {
        return;
    }
    handle->prompt = prompt == nullptr ? "" : prompt;
}

extern "C" int aura_whisper_push(aura_whisper_handle * handle, const float * samples, int n_samples,
                                  bool finalize, aura_whisper_text_callback callback, void * user_data) {
    if (handle == nullptr || handle->context == nullptr || n_samples < 0 ||
        (n_samples > 0 && samples == nullptr)) {
        return -1;
    }

    if (n_samples > 0) {
        handle->samples.insert(handle->samples.end(), samples, samples + n_samples);
    }

    const size_t available = handle->samples.size();
    if (!finalize && (available < handle->live_window_samples ||
                      available - handle->last_processed < handle->hop_samples)) {
        return 0;
    }
    if (finalize && available == 0) {
        return 0;
    }

    const size_t start = finalize || available <= handle->live_window_samples
        ? 0
        : available - handle->live_window_samples;
    const int count = static_cast<int>(available - start);
    const float * audio = handle->samples.data() + start;

    whisper_full_params params = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    params.n_threads = handle->n_threads;
    params.no_context = true;
    params.no_timestamps = true;
    params.single_segment = false;
    params.print_special = false;
    params.print_progress = false;
    params.print_realtime = false;
    params.print_timestamps = false;
    params.language = "en";
    params.temperature = 0.0f;
    if (!handle->prompt.empty()) {
        params.initial_prompt = handle->prompt.c_str();
    }

    const int result = whisper_full(handle->context, params, audio, count);
    if (result != 0) {
        return result;
    }

    handle->last_processed = available;
    if (callback != nullptr) {
        const std::string text = transcript(handle->context);
        if (!text.empty()) {
            callback(text.c_str(), finalize, user_data);
        }
    }
    return 0;
}

extern "C" const char * aura_whisper_version(void) {
    return whisper_version();
}
