import time
import zmq
import serial

PORTA_GRBL = '/dev/arduino_grbl'
PORTA_IO = '/dev/arduino_io'
BAUD_RATE = 115200

# =====================================================================
# CALIBRAÇÃO FÍSICA DO TABULEIRO (5 cm = 50 mm por casa)
# =====================================================================
TAMANHO_CASA_MM = 50.0
MEIA_CASA_MM = TAMANHO_CASA_MM / 2.0

OFFSET_X_MM = 140.0
OFFSET_Y_MM = 0.0

VELOCIDADE_ARRASTO = 800


def uci_para_mm(casa):
    col = ord(casa[0].lower()) - ord('a')
    lin = int(casa[1]) - 1
    x = OFFSET_X_MM + (col * TAMANHO_CASA_MM)
    y = OFFSET_Y_MM + (lin * TAMANHO_CASA_MM)
    return round(x, 2), round(y, 2)


def calcular_rota_segura(x_orig, y_orig, x_dest, y_dest):
    dx = x_dest - x_orig
    dy = y_dest - y_orig

    if dx == 0 or dy == 0:
        return [(x_dest, y_dest)]

    passo_x = MEIA_CASA_MM if dx > 0 else -MEIA_CASA_MM
    passo_y = MEIA_CASA_MM if dy > 0 else -MEIA_CASA_MM

    corredor_x_ini = round(x_orig + passo_x, 2)
    corredor_y_ini = round(y_orig + passo_y, 2)
    corredor_x_fim = round(x_dest - passo_x, 2)
    corredor_y_fim = round(y_dest - passo_y, 2)

    pontos = [
        (corredor_x_ini, corredor_y_ini),
        (corredor_x_fim, corredor_y_ini),
        (corredor_x_fim, corredor_y_fim),
        (x_dest, y_dest)
    ]

    rota_limpa = []
    for p in pontos:
        if not rota_limpa or rota_limpa[-1] != p:
            rota_limpa.append(p)

    return rota_limpa


def enviar_grbl(ser, comando, timeout_cmd=5.0):
    if not ser:
        print(f"[GRBL SIMULAÇÃO] -> {comando}", flush=True)
        return

    ser.write(f"{comando}\n".encode('utf-8'))
    inicio = time.time()
    while time.time() - inicio < timeout_cmd:
        resp = ser.readline().decode('utf-8', errors='ignore').strip()
        if resp == 'ok':
            break
        elif resp.startswith('error') or resp.startswith('ALARM'):
            print(f"[GRBL ALERTA] Resposta inesperada para '{comando}': {resp}", flush=True)
            break


def aguardar_parada_grbl(ser):
    if not ser:
        time.sleep(0.3)
        return

    time.sleep(0.1)
    while True:
        ser.reset_input_buffer()
        ser.write(b'?')
        status = ser.readline().decode('utf-8', errors='ignore').strip()
        if 'Idle' in status:
            break
        time.sleep(0.1)


def enviar_io(ser, byte_cmd):
    if not ser:
        print(f"[I/O SIMULAÇÃO] -> {byte_cmd.decode()}", flush=True)
        return

    ser.write(byte_cmd)
    inicio = time.time()
    while time.time() - inicio < 4.0:
        resp = ser.readline().decode('utf-8', errors='ignore').strip()
        if resp == "DONE":
            break


def executar_movimento_fisico(arduino_grbl, arduino_io, autor, uci_move):
    origem = uci_move[:2]
    destino = uci_move[2:4]
    x_orig, y_orig = uci_para_mm(origem)
    x_dest, y_dest = uci_para_mm(destino)

    waypoints = calcular_rota_segura(x_orig, y_orig, x_dest, y_dest)
    print(f"\n[SERIAL] ({autor}) {origem} ({x_orig}, {y_orig}) -> {destino} ({x_dest}, {y_dest})", flush=True)

    # 1. Vai até a origem com ímã desligado
    enviar_grbl(arduino_grbl, f"G0 X{x_orig} Y{y_orig}")
    aguardar_parada_grbl(arduino_grbl)

    # 2. Liga o eletroímã
    enviar_io(arduino_io, b'M')
    time.sleep(0.2)

    # 3. Arrasta pelos pontos da rota segura
    for wx, wy in waypoints:
        enviar_grbl(arduino_grbl, f"G1 X{wx} Y{wy} F{VELOCIDADE_ARRASTO}")
        aguardar_parada_grbl(arduino_grbl)

    # 4. Desliga o eletroímã
    enviar_io(arduino_io, b'm')
    time.sleep(0.2)

    print(f"[SERIAL] Jogada {uci_move} ({autor}) finalizada fisicamente!", flush=True)


def main():
    context = zmq.Context()

    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "PLAYER_MOVE")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "ENGINE_MOVE_VALIDATED")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "INVALID_MOVE")

    pub_robot = context.socket(zmq.PUB)
    pub_robot.bind("ipc:///tmp/robot_status.ipc")

    arduino_io = None
    try:
        arduino_io = serial.Serial(PORTA_IO, BAUD_RATE, timeout=1)
        time.sleep(2)
        arduino_io.reset_input_buffer()
        print(f"[SERIAL] Arduino I/O conectado em {PORTA_IO}", flush=True)
        enviar_io(arduino_io, b'I')
    except Exception as e:
        print(f"[SERIAL] Arduino I/O não encontrado ({e}). Modo simulação ativo.", flush=True)

    arduino_grbl = None
    try:
        arduino_grbl = serial.Serial(PORTA_GRBL, BAUD_RATE, timeout=1)
        time.sleep(2)
        arduino_grbl.reset_input_buffer()
        print(f"[SERIAL] GRBL conectado em {PORTA_GRBL}", flush=True)

        print("[SERIAL] Executando Homing ($H)...", flush=True)
        enviar_grbl(arduino_grbl, "$H", timeout_cmd=25.0)
        enviar_grbl(arduino_grbl, "G21")
        enviar_grbl(arduino_grbl, "G90")
        print("[SERIAL] Homing concluído! Origem absoluta definida.", flush=True)
    except Exception as e:
        print(f"[SERIAL] GRBL não encontrado ({e}). Modo simulação ativo.", flush=True)

    print("[SERIAL] Sistema físico pronto (Brancas e Pretas automatizadas)...", flush=True)

    while True:
        try:
            msg = sub_verified.recv_string()

            if msg.startswith("INVALID_MOVE"):
                print("[SERIAL] Jogada ilegal detectada! Acionando buzzer...", flush=True)
                enviar_io(arduino_io, b'E')

            elif msg.startswith("PLAYER_MOVE"):
                _, data = msg.split(" ", 1)
                uci_move, _ = data.split("|")
                executar_movimento_fisico(arduino_grbl, arduino_io, "JOGADOR", uci_move)
                pub_robot.send_string("ROBOT_DONE")

            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, _ = data.split("|")
                executar_movimento_fisico(arduino_grbl, arduino_io, "STOCKFISH", uci_move)
                pub_robot.send_string("ROBOT_DONE")

        except Exception as e:
            print(f"[SERIAL ERRO]: {e}", flush=True)
            time.sleep(0.1)


if __name__ == "__main__":
    main()