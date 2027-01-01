#include <jni.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "tinyasr.h"

/* Serialize calls because each upstream session owns its returned JSON. Opaque
 * IDs ensure a delayed push cannot dereference an already closed session. */
typedef struct NativeSession {
    jlong id;
    tinyasr_models *models;
    tinyasr_session *session;
    int finished;
    struct NativeSession *next;
} NativeSession;

static pthread_mutex_t sessions_lock = PTHREAD_MUTEX_INITIALIZER;
static NativeSession *sessions;
static uint64_t next_id = 1;

/* TinyASR uses UTF-8, while NewStringUTF expects JNI's modified UTF-8. */
static jstring java_utf8(JNIEnv *env, const char *value) {
    size_t length = strlen(value);
    if (length > INT_MAX) {
        jclass error = (*env)->FindClass(env, "java/lang/OutOfMemoryError");
        if (error != NULL) {
            (*env)->ThrowNew(env, error, "The speech result is too large.");
            (*env)->DeleteLocalRef(env, error);
        }
        return NULL;
    }
    jclass cls = (*env)->FindClass(env, "java/lang/String");
    if (cls == NULL) return NULL;
    jmethodID ctor = (*env)->GetMethodID(env, cls, "<init>", "([BLjava/lang/String;)V");
    if (ctor == NULL) { (*env)->DeleteLocalRef(env, cls); return NULL; }
    jbyteArray bytes = (*env)->NewByteArray(env, (jsize)length);
    jstring encoding = bytes == NULL ? NULL : (*env)->NewStringUTF(env, "UTF-8");
    jstring result = NULL;
    if (bytes != NULL && encoding != NULL && !(*env)->ExceptionCheck(env)) {
        (*env)->SetByteArrayRegion(env, bytes, 0, (jsize)length, (const jbyte *)value);
        if (!(*env)->ExceptionCheck(env)) result = (jstring)(*env)->NewObject(env, cls, ctor, bytes, encoding);
    }
    if (bytes != NULL) (*env)->DeleteLocalRef(env, bytes);
    if (encoding != NULL) (*env)->DeleteLocalRef(env, encoding);
    (*env)->DeleteLocalRef(env, cls);
    return result;
}

static void throw_io(JNIEnv *env, const char *message) {
    if ((*env)->ExceptionCheck(env)) return;
    jclass cls = (*env)->FindClass(env, "java/io/IOException");
    if (cls == NULL) return;
    jmethodID ctor = (*env)->GetMethodID(env, cls, "<init>", "(Ljava/lang/String;)V");
    jstring text = ctor == NULL ? NULL : java_utf8(env, message);
    if (text != NULL) {
        jobject error = (*env)->NewObject(env, cls, ctor, text);
        if (error != NULL) { (*env)->Throw(env, (jthrowable)error); (*env)->DeleteLocalRef(env, error); }
        (*env)->DeleteLocalRef(env, text);
    }
    (*env)->DeleteLocalRef(env, cls);
}

static char *native_utf8(JNIEnv *env, jstring value) {
    if (value == NULL) { throw_io(env, "A model path or recognition language is missing."); return NULL; }
    jclass cls = (*env)->FindClass(env, "java/lang/String");
    if (cls == NULL) return NULL;
    jmethodID method = (*env)->GetMethodID(env, cls, "getBytes", "(Ljava/lang/String;)[B");
    jstring encoding = method == NULL ? NULL : (*env)->NewStringUTF(env, "UTF-8");
    jbyteArray bytes = encoding == NULL ? NULL : (jbyteArray)(*env)->CallObjectMethod(env, value, method, encoding);
    char *result = NULL;
    if (bytes != NULL && !(*env)->ExceptionCheck(env)) {
        jsize length = (*env)->GetArrayLength(env, bytes);
        result = malloc((size_t)length + 1);
        if (result == NULL) throw_io(env, "There is not enough memory to open the speech model.");
        else {
            (*env)->GetByteArrayRegion(env, bytes, 0, length, (jbyte *)result);
            result[length] = '\0';
            if ((*env)->ExceptionCheck(env) || length == 0 || memchr(result, 0, (size_t)length) != NULL) {
                free(result); result = NULL;
                throw_io(env, "Model paths and recognition language must be nonempty and contain no null characters.");
            }
        }
    }
    if (bytes != NULL) (*env)->DeleteLocalRef(env, bytes);
    if (encoding != NULL) (*env)->DeleteLocalRef(env, encoding);
    (*env)->DeleteLocalRef(env, cls);
    return result;
}

static NativeSession *find_session(jlong id) {
    NativeSession *entry = sessions;
    while (entry != NULL && entry->id != id) entry = entry->next;
    return entry;
}

JNIEXPORT jlong JNICALL Java_com_talkies_mobile_NativeDraft_open(
        JNIEnv *env, jclass type, jstring model_path, jstring vad_path, jstring language) {
    (void)type;
    char *model = native_utf8(env, model_path);
    char *vad = model == NULL ? NULL : native_utf8(env, vad_path);
    char *lang = vad == NULL ? NULL : native_utf8(env, language);
    jlong id = 0;
    if (lang != NULL) {
        char error[512] = {0};
        pthread_mutex_lock(&sessions_lock);
        if (tinyasr_version() != 10 || next_id > INT64_MAX) {
            throw_io(env, "The bundled speech runtime is incompatible. Reinstall Talkies.");
        } else {
            NativeSession *entry = calloc(1, sizeof(*entry));
            if (entry == NULL) throw_io(env, "There is not enough memory to start transcription.");
            else {
                entry->models = tinyasr_load_file(model, vad, error, sizeof(error));
                if (entry->models != NULL) entry->session = tinyasr_session_new(entry->models, lang, NULL, 4, 0, error, sizeof(error));
                if (entry->session == NULL) {
                    tinyasr_free(entry->models); free(entry);
                    throw_io(env, error[0] == '\0' ? "The speech model could not start." : error);
                } else {
                    entry->id = (jlong)next_id++; entry->next = sessions; sessions = entry; id = entry->id;
                }
            }
        }
        pthread_mutex_unlock(&sessions_lock);
    }
    free(lang); free(vad); free(model);
    return id;
}

JNIEXPORT jstring JNICALL Java_com_talkies_mobile_NativeDraft_push(
        JNIEnv *env, jclass type, jlong id, jbyteArray pcm, jint size) {
    (void)type;
    if (pcm == NULL || size < 0 || size > 3200 || size % 2 != 0 || size > (*env)->GetArrayLength(env, pcm)) {
        throw_io(env, "Speech frames must contain at most 100 milliseconds of mono 16 kHz PCM16 audio.");
        return NULL;
    }
    jbyte bytes[3200];
    float samples[1600];
    (*env)->GetByteArrayRegion(env, pcm, 0, size, bytes);
    if ((*env)->ExceptionCheck(env)) return NULL;
    for (jint offset = 0; offset < size; offset += 2) {
        uint16_t value = (uint16_t)((uint16_t)(uint8_t)bytes[offset]
                | ((uint16_t)(uint8_t)bytes[offset + 1] << 8));
        samples[offset / 2] = (float)(int16_t)value / 32768.0f;
    }
    pthread_mutex_lock(&sessions_lock);
    NativeSession *entry = find_session(id);
    jstring result = NULL;
    if (entry == NULL || entry->finished) throw_io(env, "This transcription session has already ended.");
    else {
        const char *events = tinyasr_session_push(entry->session, samples, (size_t)size / 2);
        if (events == NULL) throw_io(env, "The speech engine could not process this audio frame.");
        else result = java_utf8(env, events);
    }
    pthread_mutex_unlock(&sessions_lock);
    return result;
}

JNIEXPORT jstring JNICALL Java_com_talkies_mobile_NativeDraft_finish(JNIEnv *env, jclass type, jlong id) {
    (void)type;
    pthread_mutex_lock(&sessions_lock);
    NativeSession *entry = find_session(id);
    jstring result = NULL;
    if (entry == NULL || entry->finished) throw_io(env, "This transcription session has already ended.");
    else {
        entry->finished = 1;
        const char *events = tinyasr_session_finish(entry->session);
        if (events == NULL) throw_io(env, "The speech engine could not finish this recording.");
        else result = java_utf8(env, events);
    }
    pthread_mutex_unlock(&sessions_lock);
    return result;
}

JNIEXPORT void JNICALL Java_com_talkies_mobile_NativeDraft_close(JNIEnv *env, jclass type, jlong id) {
    (void)env; (void)type;
    pthread_mutex_lock(&sessions_lock);
    NativeSession **link = &sessions;
    while (*link != NULL && (*link)->id != id) link = &(*link)->next;
    if (*link != NULL) {
        NativeSession *entry = *link;
        *link = entry->next;
        tinyasr_session_free(entry->session); tinyasr_free(entry->models); free(entry);
    }
    pthread_mutex_unlock(&sessions_lock);
}
