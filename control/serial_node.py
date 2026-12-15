import time
import zmq
import serial

# Portas fixadas via regra udev na Raspberry Pi
PORTA_GRBL = '/dev/arduino_grbl'
PORTA_IO = '/dev/arduino_io'
BAUD_RATE = 115200

# =====================================================================
# CALIBRAÇÃO FÍSICA DO TABULEIRO (5 cm = 50 mm por casa)
# =====================================================================
TAMANHO_CASA_MM = 50.0                # Cada quadrado tem ~5 cm (50 mm)
MEIA_CASA_MM = TAMANHO_CASA_MM / 2.0  # 25.0 mm (distância do centro até o corredor)

# Distância da origem (0,0) do homing até o centro da primeira casa útil ('a1')
OFFSET_X_MM = 140.0  # ~14 cm (borda + 2 colunas extras + meia casa)
OFFSET_Y_MM = 0.0    # Alinhado na origem Y (mude para 25.0 se Y=0 for a borda da casa e não o centro)

VELOCIDADE_ARRASTO = 800  # Velocidade controlada (F800 mm/min) com o eletroímã ligado


def uci_para_mm(casa):
    """Converte notação UCI (ex: 'e2') para coordenadas absolutas (X, Y) em milímetros."""
    col = ord(casa[0].lower()) - ord('a')  # 'a'..'h' -> 0..7
    lin = int(casa[1]) - 1                 # '1'..'8' -> 0..7
    x = OFFSET_X_MM + (col * TAMANHO_CASA_MM)
    y = OFFSET_Y_MM + (lin * TAMANHO_CASA_MM)
    return round(x, 2), round(y, 2)


def calcular_rota_segura(x_orig, y_orig, x_dest, y_dest):
    """
    Gera lista de pontos intermediários (X, Y) usando navegação em meia-grade
    pelos corredores entre as casas para evitar colisões com outras peças.
    """
    dx = x_dest - x_orig
    dy = y_dest - y_orig

    # Se o movimento for apenas reto (mesma coluna ou mesma linha), vai direto
    if dx == 0 or dy == 0:
        return [(x_dest, y_dest)]

    # Para movimentos diagonais ou em 'L' (Cavalo), navega pelos corredores (meia-casa):
    passo_x = MEIA_CASA_MM if dx > 0 else -MEIA_CASA_MM
    passo_y = MEIA_CASA_MM if dy > 0 else -MEIA_CASA_MM

    # 1. Sai do centro da casa de origem para o corredor mais próximo
    corredor_x_ini = round(x_orig + passo_x, 2)
    corredor_y_ini = round(y_orig + passo_y, 2)

    # 2. Vai pelo corredor até a borda da casa de destino
    corredor_x_fim = round(x_dest - passo_x, 2)
    corredor_y_fim = round(y_dest - passo_y, 2)

    pontos = [
        (corredor_x_ini, corredor_y_ini),  # Entra na interseção do corredor
        (corredor_x_fim, corredor_y_ini),  # Percorre o corredor horizontal
        (corredor_x_fim, corredor_y_fim),  # Percorre o corredor vertical
        (x_dest, y_dest)                   # Entra no centro da casa final
    ]

    # Remove pontos duplicados consecutivos
    rota_limpa = []
    for p in pontos:
        if not rota_limpa or rota_limpa[-1] != p:
            rota_limpa.append(p)

    return rota_limpa


def enviar_grbl(ser, comando, timeout_cmd=5.0):
    """Envia uma linha de G-code ou comando de sistema ($H) para o GRBL e aguarda o 'ok'."""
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
    """Consulta '?' em tempo real e aguarda o status voltar de 'Run' para 'Idle'."""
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
    """Envia comando de 1 byte ('I', 'E', 'M', 'm') para o Arduino de Buzzer/Eletroímã."""
    if not ser:
        print(f"[I/O SIMULAÇÃO] -> {byte_cmd.decode()}", flush=True)
        return

    ser.write(byte_cmd)
    inicio = time.time()
    while time.time() - inicio < 4.0:
        resp = ser.readline().decode('utf-8', errors='ignore').strip()
        if resp == "DONE":
            break


def main():
    context = zmq.Context()

    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "ENGINE_MOVE_VALIDATED")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "INVALID_MOVE")

    pub_robot = context.socket(zmq.PUB)
    pub_robot.bind("ipc:///tmp/robot_status.ipc")

    # 1. Conecta ao Arduino de I/O (Buzzer + Eletroímã)
    arduino_io = None
    try:
        arduino_io = serial.Serial(PORTA_IO, BAUD_RATE, timeout=1)
        time.sleep(2)
        arduino_io.reset_input_buffer()
        print(f"[SERIAL] Arduino I/O conectado em {PORTA_IO}", flush=True)
        enviar_io(arduino_io, b'I')
    except Exception as e:
        print(f"[SERIAL] Arduino I/O não encontrado ({e}). Modo simulação ativo.", flush=True)

    # 2. Conecta ao Arduino do GRBL (Motores XY)
    arduino_grbl = None
    try:
        arduino_grbl = serial.Serial(PORTA_GRBL, BAUD_RATE, timeout=1)
        time.sleep(2)
        arduino_grbl.reset_input_buffer()
        print(f"[SERIAL] GRBL conectado em {PORTA_GRBL}", flush=True)

        print("[SERIAL] Executando Homing ($H)...", flush=True)
        enviar_grbl(arduino_grbl, "$H", timeout_cmd=25.0)  # Aguarda até 25s pelo homing completo
        enviar_grbl(arduino_grbl, "G21")                    # Milímetros
        enviar_grbl(arduino_grbl, "G90")                    # Coordenadas absolutas
        print("[SERIAL] Homing concluído! Origem absoluta definida.", flush=True)
    except Exception as e:
        print(f"[SERIAL] GRBL não encontrado ({e}). Modo simulação ativo.", flush=True)

    print("[SERIAL] Sistema físico pronto (Casa 50mm | Offset X: 140mm | Offset Y: 0mm)...", flush=True)

    while True:
        try:
            msg = sub_verified.recv_string()

            if msg.startswith("INVALID_MOVE"):
                print("[SERIAL] Jogada ilegal detectada! Acionando buzzer...", flush=True)
                enviar_io(arduino_io, b'E')

            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")

                origem = uci_move[:2]
                destino = uci_move[2:4]
                x_orig, y_orig = uci_para_mm(origem)
                x_dest, y_dest = uci_para_mm(destino)

                # Calcula todos os pontos da trajetória (direta ou pelos corredores)
                waypoints = calcular_rota_segura(x_orig, y_orig, x_dest, y_dest)

                print(f"\n[SERIAL] Jogada {origem} ({x_orig}, {y_orig}) -> {destino} ({x_dest}, {y_dest})", flush=True)

                # Passo 1: Vai rápido (G0) até a casa de origem com o eletroímã desligado
                enviar_grbl(arduino_grbl, f"G0 X{x_orig} Y{y_orig}")
                aguardar_parada_grbl(arduino_grbl)

                # Passo 2: Liga o eletroímã ('M')
                enviar_io(arduino_io, b'M')
                time.sleep(0.2)

                # Passo 3: Arrasta a peça passando por cada ponto da rota segura
                for wx, wy in waypoints:
                    enviar_grbl(arduino_grbl, f"G1 X{wx} Y{wy} F{VELOCIDADE_ARRASTO}")
                    aguardar_parada_grbl(arduino_grbl)

                # Passo 4: Desliga o eletroímã ('m')
                enviar_io(arduino_io, b'm')
                time.sleep(0.2)

                print(f"[SERIAL] Jogada {uci_move} finalizada fisicamente!", flush=True)
                pub_robot.send_string("ROBOT_DONE")

        except Exception as e:
            print(f"[SERIAL ERRO]: {e}", flush=True)
            time.sleep(0.1)


if __name__ == "__main__":
    main()