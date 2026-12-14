# Estação Meteorológica & Presença Inteligente — Arduino Uno + DHT11 + PIR

Central inteligente de mesa com **Arduino Uno**, sensor de Temperatura e Umidade **`DHT11`** e sensor de Presença/Movimento **`PIR (HC-SR501)`**, com painel Web em tempo real, gráficos históricos, diagnóstico de conforto térmico, **Modo Eco-Tela** (escurece sozinho quando não há ninguém na mesa) e **Modo Sentinela (alarme de intruso)**.

## Demonstração em Execução Real

![Painel da Estação Meteorológica & Presença Inteligente rodando ao vivo](assets/weather-station-live.png)

## Esquema de Ligação (6 Fios Direto no Uno — Sem Protoboard nem Resistor!)

O firmware ativa o resistor de *pull-up* interno do ATmega328P no pino `D2`, permitindo ligar o `DHT11` de 4 pinos diretamente no Uno com jumpers curtos!

### 1) Sensor `DHT11` (caixinha azul furadinha)
Olhando a **grade azul furadinha DE FRENTE** com os **4 ferrinhos apontando para baixo**, da **ESQUERDA para a DIREITA**:

| Pino do DHT11 (Esq → Dir) | Pino no Arduino Uno | Função |
| :--- | :--- | :--- |
| **Pino 1 (Esquerda)** | **`5V`** | Alimentação 5V |
| **Pino 2** | **`2`** *(Digital `2`)* | Sinal de Dados (`DATA`) |
| **Pino 3** | *(deixe livre / sem fio)* | Não conectado (`NC`) |
| **Pino 4 (Direita)** | **`GND`** | Terra |

### 2) Sensor de Presença `PIR (HC-SR501)` (cúpula branca)
*(Dica: você pode puxar de leve a tampinha plástica branca para ver escrito `VCC`, `OUT` e `GND` na placa verde!)*

| Pino do PIR | Pino no Arduino Uno | Função |
| :--- | :--- | :--- |
| **`VCC`** | **`IOREF`** *(ao lado do `RESET`/`3.3V` — entrega 5V direto no Uno R3!)* | Alimentação 5V |
| **`OUT` (pino do meio)** | **`3`** *(Digital `~3`)* | Sinal de Movimento |
| **`GND`** | **`GND`** *(qualquer outro `GND` livre do Uno)* | Terra |

*(Opcional: Buzzer `+` no pino **`A1`** e `-` no terceiro **`GND`** para sirene física no Modo Sentinela).*

## Comandos Rápidos

```bash
make build        # Compila o firmware
make upload       # Compila e grava no Arduino Uno conectado
make weather      # Abre o Painel Inteligente no navegador (http://127.0.0.1:8770)
make weather-cli  # Abre o monitor ao vivo direto no terminal
make check        # Verifica rapidamente a telemetria USB
```
