import time
import zmq


def main():
    context = zmq.Context()

    # publica estados: 'PLAYER', 'MODEL_THINKING <FEN>', 'ROBOT_MOVING_PLAYER', 'ROBOT_MOVING_ENGINE', 'RESET'
    pub_state = context.socket(zmq.PUB)
    pub_state.bind("ipc:///tmp/state_machine.ipc")

    # escuta o verificador e o nó serial (status físico do robô)
    sub_verified = context.socket(zmq.SUB)
    sub_verified.connect("ipc:///tmp/verified_state.ipc")
    sub_verified.connect("ipc:///tmp/robot_status.ipc")
    sub_verified.setsockopt_string(zmq.SUBSCRIBE, "")

    print("Orquestrador iniciado. Aguardando estabilização das conexões IPC...", flush=True)
    time.sleep(2)

    current_state = "PLAYER"
    pending_fen = None  # Guarda a FEN do jogador enquanto o robô move a peça branca

    print(f"\nStarting match, now its: {current_state} turn to play", flush=True)
    pub_state.send_string(current_state)

    while True:
        try:
            msg = sub_verified.recv_string()
            print(f"\nEvent received: {msg}", flush=True)

            # 1. Jogador falou uma jogada válida -> robô move a peça branca primeiro
            if msg.startswith("PLAYER_MOVE"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")
                print(f"Human move alright ({uci_move}). Moving player piece...", flush=True)

                pending_fen = fen
                current_state = "ROBOT_MOVING_PLAYER"
                print(f"Changing state to: {current_state}", flush=True)
                pub_state.send_string(current_state)

            # Jogada ilegal -> mantém turno do jogador
            elif msg.startswith("INVALID_MOVE"):
                print("Invalid move, player tries again", flush=True)
                current_state = "PLAYER"
                pub_state.send_string(current_state)

            # 2. Stockfish calculou e validou -> robô move a peça preta
            elif msg.startswith("ENGINE_MOVE_VALIDATED"):
                _, data = msg.split(" ", 1)
                uci_move, fen = data.split("|")
                print(f"Engines move: ({uci_move}) validated. Moving engine piece...", flush=True)

                pending_fen = None
                current_state = "ROBOT_MOVING_ENGINE"
                print(f"Changing state to: {current_state}", flush=True)
                pub_state.send_string(current_state)

            # 3. Robô terminou um movimento físico -> decide se chama o Stockfish ou libera o jogador
            elif msg.startswith("ROBOT_DONE"):
                if pending_fen is not None:
                    print("Player piece moved. Now calling Stockfish...", flush=True)
                    current_state = f"MODEL_THINKING {pending_fen}"
                    pending_fen = None
                else:
                    print("Engine piece moved. Back to player state", flush=True)
                    current_state = "PLAYER"

                print(f"Changing state to: {current_state}", flush=True)
                pub_state.send_string(current_state)

            elif msg.startswith("GAME_OVER"):
                result = msg.split(" ", 1)[1]
                print(f"\nMate detected, result is: {result}", flush=True)

            elif msg.startswith("BOARD_RESET"):
                print("Reseting board", flush=True)
                pending_fen = None
                current_state = "PLAYER"
                pub_state.send_string(current_state)

        except KeyboardInterrupt:
            print("\nEncerrando orquestrador...", flush=True)
            break
        except Exception as e:
            print(f"Error in the state machine: {e}", flush=True)
            time.sleep(0.1)


if __name__ == "__main__":
    main()