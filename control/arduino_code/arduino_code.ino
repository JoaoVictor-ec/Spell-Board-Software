const int pinoBuzzer = 9;
const int pinoIma = 10;

// Se o módulo relé for Active LOW (liga no LOW), inverta HIGH e LOW abaixo:
const int IMA_LIGADO = HIGH;
const int IMA_DESLIGADO = LOW;

void setup() {
  Serial.begin(115200);
  
  pinMode(pinoBuzzer, OUTPUT);
  digitalWrite(pinoBuzzer, LOW);
  
  pinMode(pinoIma, OUTPUT);
  digitalWrite(pinoIma, IMA_DESLIGADO); // Garante que nasce desligado
}

void loop() {
  if (Serial.available() > 0) {
    char cmd = Serial.read();

    if (cmd == 'I') {
      // 'I' = Inicialização (2 bipes curtos)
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
      // 'M' = Liga eletroímã
      digitalWrite(pinoIma, IMA_LIGADO);
      Serial.println("DONE");
    }
    else if (cmd == 'm') {
      // 'm' = Desliga eletroímã
      digitalWrite(pinoIma, IMA_DESLIGADO);
      Serial.println("DONE");
    }
  }
}

void tocarBuzzer(int duracaoMs) {
  digitalWrite(pinoBuzzer, HIGH);
  delay(duracaoMs);
  digitalWrite(pinoBuzzer, LOW);
}
