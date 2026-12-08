#include <DHT.h>

#define DHTPIN 2
#define DHTTYPE DHT11

#define MQ2_AO A1
#define MQ2_DO 3
#define BUZZER 7

#define MQ2_ALERT_THRESHOLD 400

DHT dht(DHTPIN, DHTTYPE);

void setup() {
  Serial.begin(9600);

  dht.begin();

  pinMode(MQ2_DO, INPUT);
  pinMode(BUZZER, OUTPUT);

  digitalWrite(BUZZER, LOW);

  Serial.println("DHT11 + MQ-2 + Buzzer");
  delay(2000);
}

void loop() {
  float temperature = dht.readTemperature();
  float humidity = dht.readHumidity();

  int gasValue = analogRead(MQ2_AO);
  int gasDigital = digitalRead(MQ2_DO);

  Serial.println("------------------------");

  if (isnan(temperature) || isnan(humidity)) {
    Serial.println("DHT11 reading failed!");
  } else {
    Serial.print("Temperature: ");
    Serial.print(temperature);
    Serial.println(" C");

    Serial.print("Humidity: ");
    Serial.print(humidity);
    Serial.println(" %");
  }

  Serial.print("MQ-2 Analog: ");
  Serial.println(gasValue);

  Serial.print("MQ-2 Digital: ");
  Serial.println(gasDigital);

  if (gasValue >= MQ2_ALERT_THRESHOLD) {
    digitalWrite(BUZZER, HIGH);
    Serial.println("WARNING: GAS SENSOR THRESHOLD EXCEEDED!");
    Serial.println("BUZZER: ON");
  } else {
    digitalWrite(BUZZER, LOW);
    Serial.println("Gas threshold not exceeded.");
    Serial.println("BUZZER: OFF");
  }

  delay(1000);
}