#pragma once

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct aura_whisper_handle aura_whisper_handle;
typedef void (*aura_whisper_text_callback)(const char * text, bool is_final, void * user_data);

aura_whisper_handle * aura_whisper_create(const char * model_path, int n_threads);
void aura_whisper_destroy(aura_whisper_handle * handle);
void aura_whisper_reset(aura_whisper_handle * handle);
void aura_whisper_set_prompt(aura_whisper_handle * handle, const char * prompt);
int aura_whisper_push(aura_whisper_handle * handle, const float * samples, int n_samples,
                      bool finalize, aura_whisper_text_callback callback, void * user_data);
const char * aura_whisper_version(void);

#ifdef __cplusplus
}
#endif
