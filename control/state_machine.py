import time
import zmq


def main():
    # inicia a comunicação via zeromq
    context = zmq.Context()

    # publica estados para os outros nós
    # tópicos publicados: 'PLAYER', 'MODEL_THINKING <FEN>', 'ROBOT_MOVING', 'RESET'
    pub_state = context.socket(zmq.PUB)
    pub_state.bind("ipc:///tmp/state_machine.ipc")

    # escuta o verificador e o nó serial (status físico do robô)
    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.connect("ipc:///tmp/robot_status.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "")

    # timeout pra conexões iniciarem automaticamente
    print("Orquestrador iniciado. Aguardando estabilização das conexões IPC...", flush=True)
    time.sleep(2)

    # inicia como player turn
    current_state = "PLAYER"
    print(f"\nStarting match, now its: {current_state} turn to play", flush=True)
    pub_state.send_string(current_state)

    # loop de eventos
    while True:
        try:
            # recebe a mensagem do verificador ou do serial_node
            msg = sub_verified.recv_string()
            print(f"\nEvent received: {msg}", flush=True)

            # jogador humano fez uma jogada válida
            if msg.startswith("PLAYER_MOVE"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")
                print(f"Human move alright ({uci_move})", flush=True)

                current_state = f"MODEL_THINKING {fen}"
                print(f"Changing state to: {current_state}", flush=True)
                pub_state.send_string(current_state)

            # jogador fez um movimento ilegal, mantém o turno do player
            elif msg.startswith("INVALID_MOVE"):
                print("Invalid move, player tries again", flush=True)
                current_state = "PLAYER"
                pub_state.send_string(current_state)

            # stockfish fez um movimento legal -> bloqueia áudio e aguarda movimento físico
            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")
                print(f"Engines move: ({uci_move}) validated. Moving robot...", flush=True)

                current_state = "ROBOT_MOVING"
                print(f"Changing state to: {current_state}", flush=True)
                pub_state.send_string(current_state)

            # robô concluiu o movimento físico e desligou o eletroímã -> libera turno do player
            elif msg.startswith("ROBOT_DONE"):
                print("Robot finished physical movement. Back to player state", flush=True)
                current_state = "PLAYER"
                pub_state.send_string(current_state)

            # verifica estado que o jogo acabou
            elif msg.startswith("GAME_OVER"):
                result = msg.split(" ", 1)[1]
                print(f"\nMate detected, result is: {result}", flush=True)

            # verifica estado que reseta o tabuleiro
            elif msg.startswith("BOARD_RESET"):
                print("Reseting board", flush=True)
                current_state = "PLAYER"
                pub_state.send_string(current_state)

        # ctrl + C
        except KeyboardInterrupt:
            print("\nEncerrando orquestrador...", flush=True)
            break
        except Exception as e:
            print(f"Error in the state machine: {e}", flush=True)
            time.sleep(0.1)


if __name__ == "__main__":
    main()