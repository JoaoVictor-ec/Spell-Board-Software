import os
import time
import numpy as np
import onnxruntime as ort
import sounddevice as sd
import zmq

def find_mic_index():
    try:
        devices = sd.query_devices()
        for idx, dev in enumerate(devices):
            dev_name = dev['name'].lower()
            if ('usb' in dev_name or 'composite' in dev_name) and dev['max_input_channels'] > 0:
                print(f"[ÁUDIO] Microfone USB detectado: '{dev['name']}' (Índice {idx})", flush=True)
                return idx
    except Exception as e:
        print(f"[AVISO ÁUDIO] Erro ao listar dispositivos: {e}", flush=True)
    
    print("[ÁUDIO] Usando dispositivo de áudio padrão.", flush=True)
    return None

def resample_audio(audio_chunk, orig_sr, target_sr=16000):
    if orig_sr == target_sr:
        return audio_chunk.astype(np.float32)
    duration = len(audio_chunk) / orig_sr
    target_length = int(duration * target_sr)
    orig_time = np.linspace(0, duration, len(audio_chunk), endpoint=False)
    target_time = np.linspace(0, duration, target_length, endpoint=False)
    return np.interp(target_time, orig_time, audio_chunk).astype(np.float32)

context_a = zmq.Context()
sender_a = context_a.socket(zmq.PUSH)
sender_a.connect("ipc:///tmp/audio_filtrado.ipc")

context_machine = zmq.Context()
subscriber_machine = context_machine.socket(zmq.SUB)
subscriber_machine.connect("ipc:///tmp/state_machine.ipc")
subscriber_machine.setsockopt_string(zmq.SUBSCRIBE, 'PLAYER')
subscriber_machine.setsockopt_string(zmq.SUBSCRIBE, 'MODEL')
subscriber_machine.setsockopt_string(zmq.SUBSCRIBE, 'ROBOT_MOVING')
subscriber_machine.setsockopt_string(zmq.SUBSCRIBE, 'RESET')

TARGET_SAMPLE_RATE = 16000
FRAME_DURATION = 0.032  # 32ms por bloco
TARGET_FRAME_SIZE = int(TARGET_SAMPLE_RATE * FRAME_DURATION)  # 512 amostras
CONTEXT_SIZE = 64

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VAD_MODEL_PATH = os.path.join(SCRIPT_DIR, 'silero_vad.onnx')

if not os.path.exists(VAD_MODEL_PATH):
    print(f"[ERRO ÁUDIO] Modelo VAD não encontrado em: {VAD_MODEL_PATH}", flush=True)
    exit(1)

vad_session = ort.InferenceSession(VAD_MODEL_PATH)
vad_state = np.zeros((2, 1, 128), dtype=np.float32)
vad_context = np.zeros(CONTEXT_SIZE, dtype=np.float32)

# Calibrado para não cortar consoantes leves ("bishop f1 to c4") e ignorar ruído de fundo
def is_speech_silero(audio_chunk, threshold=0.45, vol_threshold=0.05):
    global vad_state, vad_context
    
    input_audio = np.concatenate([vad_context, audio_chunk]).reshape(1, -1).astype(np.float32)
    vad_context = audio_chunk[-CONTEXT_SIZE:]
    
    inputs = {
        'input': input_audio,
        'state': vad_state,
        'sr': np.array(TARGET_SAMPLE_RATE, dtype=np.int64)
    }
    
    try:
        outputs = vad_session.run(None, inputs)
        prob_speech = float(outputs[0].flatten()[0])
        vad_state = outputs[1]
    except Exception:
        prob_speech = 0.0

    max_vol = float(np.max(np.abs(audio_chunk)))
    speech_detected = (prob_speech > threshold) and (max_vol > vol_threshold)
    
    return prob_speech, max_vol, speech_detected

def reset_vad_state():
    global vad_state, vad_context
    vad_state = np.zeros((2, 1, 128), dtype=np.float32)
    vad_context = np.zeros(CONTEXT_SIZE, dtype=np.float32)

mic_idx = find_mic_index()

try:
    dev_info = sd.query_devices(mic_idx, 'input')
    native_sr = int(dev_info['default_samplerate'])
except Exception:
    native_sr = 44100

try:
    capture_sr = TARGET_SAMPLE_RATE
    capture_frame_size = TARGET_FRAME_SIZE
    stream = sd.InputStream(
        device=mic_idx,
        samplerate=capture_sr,
        channels=1,
        dtype='float32',
        blocksize=capture_frame_size
    )
    stream.start()
    print("[ÁUDIO] Capturando em 16 kHz nativo.", flush=True)
except Exception as err:
    capture_sr = native_sr
    capture_frame_size = int(native_sr * FRAME_DURATION)
    print(f"[AVISO ÁUDIO] Usando taxa nativa ({capture_sr} Hz) com re-amostragem.", flush=True)
    stream = sd.InputStream(
        device=mic_idx,
        samplerate=capture_sr,
        channels=1,
        dtype='float32',
        blocksize=capture_frame_size
    )
    stream.start()

current_turn = 'PLAYER'
speech_buffer = []
is_speaking = False
silence_counter = 0
consecutive_peaks = 0

MAX_SILENCE_CHUNKS = 12     # ~380ms de silêncio já encerra e envia (bem mais rápido)
MAX_SPEECH_CHUNKS = 110     # ~3.5s máximo por comando (impede travar em ruído)
MIN_CONSECUTIVE_PEAKS = 2   # 2 blocos seguidos (~64ms) já confirma voz sem cortar início da palavra

last_debug_time = time.time()
print(">>> [MIC] PRONTO E OUVINDO (Turno: PLAYER) <<<", flush=True)

try:
    while True:
        try:
            while True:
                try:
                    raw_turn = subscriber_machine.recv_string(flags=zmq.NOBLOCK)
                    state_tag = raw_turn.split()[0] if raw_turn else ''
                    
                    if state_tag in ('PLAYER', 'RESET'):
                        new_turn = 'PLAYER'
                    else:
                        new_turn = 'MODEL'

                    if new_turn != current_turn:
                        current_turn = new_turn
                        speech_buffer.clear()
                        is_speaking = False
                        silence_counter = 0
                        consecutive_peaks = 0
                        reset_vad_state()
                        if current_turn == 'PLAYER':
                            print("\n>>> [MIC] LIBERADO PARA VOCÊ FALAR <<<", flush=True)
                        else:
                            print(f"\n>>> [MIC] PAUSADO ({state_tag}) <<<", flush=True)
                except zmq.Again:
                    break

            frame, _ = stream.read(capture_frame_size)

            if current_turn == 'PLAYER':
                raw_audio = frame.flatten()

                if capture_sr != TARGET_SAMPLE_RATE:
                    audio_16k = resample_audio(raw_audio, capture_sr, TARGET_SAMPLE_RATE)
                else:
                    audio_16k = raw_audio

                prob_speech, max_vol, speech_detected = is_speech_silero(audio_16k)

                if time.time() - last_debug_time > 1.0:
                    print(f"[MIC STATUS] Vol: {max_vol:.3f} | Prob: {prob_speech:.2f}", flush=True)
                    last_debug_time = time.time()

                if speech_detected:
                    consecutive_peaks += 1
                    speech_buffer.append(audio_16k)
                    silence_counter = 0

                    if not is_speaking and consecutive_peaks >= MIN_CONSECUTIVE_PEAKS:
                        print(f">>> [MIC] GRAVANDO FALA... (Vol: {max_vol:.2f} | Prob: {prob_speech:.2f})", flush=True)
                        is_speaking = True

                elif is_speaking:
                    speech_buffer.append(audio_16k)
                    silence_counter += 1

                    if silence_counter >= MAX_SILENCE_CHUNKS or len(speech_buffer) >= MAX_SPEECH_CHUNKS:
                        duracao = len(speech_buffer) * FRAME_DURATION
                        print(f">>> [MIC] ENVIADO PRO WHISPER ({duracao:.2f}s de áudio)", flush=True)
                        full_audio = np.concatenate(speech_buffer)
                        sender_a.send(full_audio.tobytes())

                        speech_buffer.clear()
                        is_speaking = False
                        silence_counter = 0
                        consecutive_peaks = 0
                        reset_vad_state()

                elif consecutive_peaks > 0:
                    speech_buffer.clear()
                    consecutive_peaks = 0

        except Exception as e:
            print(f"[ERRO ÁUDIO]: {e}", flush=True)
finally:
    stream.stop()
    stream.close()