const int pinoBuzzer = 9;

void setup() {
  Serial.begin(115200);
  pinMode(pinoBuzzer, OUTPUT);
}

void loop() {
  // Verifica a serial sem travar o loop principal (ideal para conviver com os motores)
  if (Serial.available() > 0) {
    char cmd = Serial.read(); // Lê apenas 1 byte instantaneamente

    if (cmd == 'I') {
      // 'I' = Inicialização da Rasp (2 bipes curtos)
      tocarBuzzer(100);
      delay(100);
      tocarBuzzer(100);
      Serial.println("DONE");
    } 
    else if (cmd == 'E') {
      // 'E' = Erro / Jogada Ilegal (1 bipe longo)
      tocarBuzzer(600);
      Serial.println("DONE");
    }
    else if (cmd == 'M') {
      // 'M' = Futuro comando de movimento do plotter (ex: M,e2,e4)
      String coords = Serial.readStringUntil('\n');
      // Aqui entrará a lógica do seu repositório de coordenadas
      Serial.println("DONE");
    }
  }

  // O restante do loop livre para o controle contínuo das coordenadas/motores
}

void tocarBuzzer(int duracaoMs) {
  digitalWrite(pinoBuzzer, HIGH);
  delay(duracaoMs);
  digitalWrite(pinoBuzzer, LOW);
}
