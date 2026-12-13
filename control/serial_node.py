import time
import zmq
import serial

# Portas fixadas via regra udev (/etc/udev/rules.d/99-arduinos.rules)
PORTA_GRBL = '/dev/arduino_grbl'
PORTA_IO = '/dev/arduino_io'
BAUD_RATE = 115200

# =====================================================================
# CALIBRAÇÃO FÍSICA DO TABULEIRO (Ajustar conforme as medidas reais)
# =====================================================================
TAMANHO_CASA_MM = 40.0    # Tamanho de cada quadrado em mm
OFFSET_X_MM = 10.0        # Distância da origem (0,0) até o centro da casa 'a1' em X
OFFSET_Y_MM = 10.0        # Distância da origem (0,0) até o centro da casa 'a1' em Y
VELOCIDADE_ARRASTO = 800  # Velocidade controlada (F800 mm/min) com o eletroímã ligado


def uci_para_mm(casa):
    """Converte notação UCI (ex: 'e2') para coordenadas absolutas (X, Y) em milímetros."""
    col = ord(casa[0].lower()) - ord('a')  # 'a'..'h' -> 0..7
    lin = int(casa[1]) - 1                 # '1'..'8' -> 0..7
    x = OFFSET_X_MM + (col * TAMANHO_CASA_MM)
    y = OFFSET_Y_MM + (lin * TAMANHO_CASA_MM)
    return round(x, 2), round(y, 2)


def enviar_grbl(ser, comando):
    """Envia uma linha de G-code para o GRBL e aguarda a confirmação 'ok'."""
    if not ser:
        print(f"[GRBL SIMULAÇÃO] -> {comando}", flush=True)
        return

    ser.write(f"{comando}\n".encode('utf-8'))
    while True:
        resp = ser.readline().decode('utf-8', errors='ignore').strip()
        if resp == 'ok':
            break
        elif resp.startswith('error') or resp.startswith('ALARM'):
            print(f"[GRBL ALERTA] Resposta inesperada para '{comando}': {resp}", flush=True)
            break


def aguardar_parada_grbl(ser):
    """Consulta '?' em tempo real e aguarda o status voltar de 'Run' para 'Idle'."""
    if not ser:
        time.sleep(1.0)
        return

    time.sleep(0.1)  # Pequena pausa para garantir que o GRBL iniciou o movimento
    while True:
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

    # Subscreve nos tópicos de validação e jogadas da engine
    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "ENGINE_MOVE_VALIDATED")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "INVALID_MOVE")

    # Publica quando o robô concluir o movimento físico
    pub_robot = context.socket(zmq.PUB)
    pub_robot.bind("ipc:///tmp/robot_status.ipc")

    # 1. Conecta ao Arduino de I/O (Buzzer + Eletroímã)
    arduino_io = None
    try:
        arduino_io = serial.Serial(PORTA_IO, BAUD_RATE, timeout=1)
        time.sleep(2)  # Aguarda reset automático da serial do Arduino
        arduino_io.reset_input_buffer()
        print(f"[SERIAL] Arduino I/O conectado em {PORTA_IO}", flush=True)
        enviar_io(arduino_io, b'I')  # Dispara bipe de 2,5s confirmando boot
    except Exception as e:
        print(f"[SERIAL] Arduino I/O não encontrado ({e}). Modo simulação ativo.", flush=True)

    # 2. Conecta ao Arduino do GRBL (Controle dos motores XY)
    arduino_grbl = None
    try:
        arduino_grbl = serial.Serial(PORTA_GRBL, BAUD_RATE, timeout=1)
        time.sleep(2)  # Aguarda inicialização do firmware GRBL
        arduino_grbl.reset_input_buffer()
        print(f"[SERIAL] GRBL conectado em {PORTA_GRBL}", flush=True)

        # Configuração inicial do GRBL
        enviar_grbl(arduino_grbl, "$X")   # Destrava alarmes (troque por "$H" se usar fim de curso)
        enviar_grbl(arduino_grbl, "G21")  # Define unidade em milímetros
        enviar_grbl(arduino_grbl, "G90")  # Define coordenadas absolutas
    except Exception as e:
        print(f"[SERIAL] GRBL não encontrado ({e}). Modo simulação ativo.", flush=True)

    print("[SERIAL] Sistema físico pronto e aguardando jogadas...", flush=True)

    while True:
        try:
            msg = sub_verified.recv_string()

            # Caso 1: Jogada inválida -> Bipe curto de alerta
            if msg.startswith("INVALID_MOVE"):
                print("[SERIAL] Jogada ilegal detectada! Acionando buzzer...", flush=True)
                enviar_io(arduino_io, b'E')

            # Caso 2: Jogada válida da Engine -> Movimenta a peça no tabuleiro
            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")

                origem = uci_move[:2]
                destino = uci_move[2:4]
                x_orig, y_orig = uci_para_mm(origem)
                x_dest, y_dest = uci_para_mm(destino)

                print(f"\n[SERIAL] Executando {origem} ({x_orig}, {y_orig}) -> {destino} ({x_dest}, {y_dest})", flush=True)

                # Passo 1: Vai rápido (G0) até a casa de origem com o eletroímã desligado
                enviar_grbl(arduino_grbl, f"G0 X{x_orig} Y{y_orig}")
                aguardar_parada_grbl(arduino_grbl)

                # Passo 2: Liga o eletroímã ('M') para prender a peça
                enviar_io(arduino_io, b'M')
                time.sleep(0.2)

                # Passo 3: Arrasta a peça suavemente (G1 F800) até a casa de destino
                enviar_grbl(arduino_grbl, f"G1 X{x_dest} Y{y_dest} F{VELOCIDADE_ARRASTO}")
                aguardar_parada_grbl(arduino_grbl)

                # Passo 4: Desliga o eletroímã ('m') para soltar a peça
                enviar_io(arduino_io, b'm')
                time.sleep(0.2)

                print(f"[SERIAL] Jogada {uci_move} finalizada fisicamente!", flush=True)
                pub_robot.send_string("ROBOT_DONE")

        except Exception as e:
            print(f"[SERIAL ERRO]: {e}", flush=True)
            time.sleep(0.1)


if __name__ == "__main__":
    main()