ARDUINO_CLI ?= $(shell command -v arduino-cli 2>/dev/null || echo $(HOME)/.local/bin/arduino-cli)
FQBN        := arduino:avr:uno
PORT        ?= $(shell ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | head -n 1)

.PHONY: build upload weather weather-cli check monitor ports

build:
	$(ARDUINO_CLI) compile --fqbn $(FQBN) .

upload: build
	@if [ -z "$(PORT)" ]; then \
		echo "Erro: Nenhum Arduino detectado em /dev/ttyACM* ou /dev/ttyUSB*."; \
		exit 1; \
	fi
	$(ARDUINO_CLI) upload -p $(PORT) --fqbn $(FQBN) .

weather:
	python3 weather_ui.py

weather-cli:
	python3 weather_ui.py --cli

check:
	python3 weather_ui.py --check $(if $(PORT),-p $(PORT),)

monitor:
	$(ARDUINO_CLI) monitor -p $(PORT) -c baudrate=115200

ports:
	$(ARDUINO_CLI) board list
