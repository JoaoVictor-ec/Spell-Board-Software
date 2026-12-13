import time
import glob
import zmq
import serial

BAUD_RATE = 115200

def encontrar_porta_arduino():
    """Procura automaticamente se o Arduino está em ttyUSB ou ttyACM."""
    portas = glob.glob('/dev/ttyUSB*') + glob.glob('/dev/ttyACM*')
    return portas[0] if portas else None

def uci_to_coordinates(uci_move):
    """
    Placeholder Function: Converts 'e2e4' to physical XY positions.
    """
    origem = uci_move[:2]
    destino = uci_move[2:]
    return f"M,{origem},{destino}"

def main():
    context = zmq.Context()

    # Escuta as validações vindas do verifier.py
    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "ENGINE_MOVE_VALIDATED")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "INVALID_MOVE")

    # Canal próprio para avisar a state_machine (sem conflitar com o verifier)
    pub_robot = context.socket(zmq.PUB)
    pub_robot.bind("ipc:///tmp/robot_status.ipc")

    # Tenta conectar no Arduino
    arduino = None
    porta = encontrar_porta_arduino()
    
    if porta:
        try:
            arduino = serial.Serial(porta, BAUD_RATE, timeout=1)
            print(f"[SERIAL] Conectado ao Arduino na porta {porta}", flush=True)
            time.sleep(2)  # Aguarda o auto-reset do Arduino ao abrir a serial
            
            # Dispara o bipe de inicialização ('I') para confirmar boot e conexão USB
            arduino.write(b'I')
            print("[SERIAL] Sinal de inicialização ('I') enviado ao buzzer!", flush=True)
        except Exception as e:
            print(f"[SERIAL ERRO] Falha ao abrir {porta}: {e}", flush=True)
            arduino = None
    else:
        print("[SERIAL] Nenhum Arduino encontrado na USB. Rodando em MODO SIMULAÇÃO.", flush=True)

    print("[SERIAL] Nó Serial pronto e aguardando eventos...", flush=True)

    while True:
        try:
            msg = sub_verified.recv_string()

            # 1. Jogada Ilegal do Jogador -> Bipe de Erro ('E')
            if msg.startswith("INVALID_MOVE"):
                print("[SERIAL] Jogada inválida detectada! Enviando 'E' para o buzzer...", flush=True)
                if arduino:
                    arduino.write(b'E')
                else:
                    print("[SERIAL SIMULAÇÃO] *BEEP LONGO DE ERRO*", flush=True)

            # 2. Jogada Validada da Engine -> Futuro movimento do robô
            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")
                
                print(f"\n[SERIAL] Comando de movimento recebido: {uci_move}", flush=True)
                comando_fisico = uci_to_coordinates(uci_move)
                
                if arduino:
                    arduino.write(f"{comando_fisico}\n".encode('utf-8'))
                    print(f"[SERIAL] Enviado ao Arduino: {comando_fisico}", flush=True)
                    
                    # Aguarda o Arduino confirmar que terminou o movimento
                    inicio = time.time()
                    while time.time() - inicio < 15:  # Timeout de segurança de 15s
                        resposta = arduino.readline().decode('utf-8', errors='ignore').strip()
                        if resposta == "DONE":
                            break
                        time.sleep(0.05)
                else:
                    print(f"[SERIAL SIMULAÇÃO] Movendo peça... ({comando_fisico})", flush=True)
                    time.sleep(2)

                print("[SERIAL] Movimento concluído!", flush=True)
                pub_robot.send_string("ROBOT_DONE")

        except Exception as e:
            print(f"[SERIAL ERRO NO LOOP]: {e}", flush=True)
            time.sleep(0.1)

if __name__ == "__main__":
    main()