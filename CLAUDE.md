# Farol: agente de Texas Hold'em

Lee también `docs/estado.md`: qué está hecho, qué falta y en qué orden.

## Gasto de tokens: la regla más importante

El usuario ya sufrió un corte por el límite de 5 horas y se ha quejado varias veces de que se haga todo en
un solo chat. El límite es de toda la cuenta: lo comparten todos los chats.

- Una pieza de `docs/estado.md` por chat. Al acabarla, o si el chat se alarga (más de unos 150.000 tokens
  en `context_usage` de `get_session`), guarda, actualiza `docs/estado.md`, haz push y abre el siguiente
  chat («POKER 3», «POKER 4»…) con `create_session`, en esta misma rama. Después no sigas en el viejo.
- Si el usuario pide cambiar de chat, se cambia en ese momento, sin terminar nada antes.
- Un solo chat trabajando a la vez y sin ayudantes (`Agent`): cuatro en paralelo causaron el corte.
- Commit y push al terminar cada paso, para que un corte no pierda nada.
- Salidas cortas en los comandos y leer solo los trozos de archivo que hagan falta.

## Con el usuario

Habla español y no programa: respuestas cortas, sin jerga. No repitas preguntas que ya están decididas en
`docs/estado.md`. No abras pull requests si no lo pide. Su correo es privado.

## Estructura

- `motor/`: cerebro en Rust. `farol-core` se compila a WebAssembly y lo usan igual el navegador y Python;
  `farol-cli` entrena el plan y mide la fuerza.
- `agente/farol/`: programa en Python. `pilot.py` (bucle), `follower.py` (reconstruye la mano),
  `screen.py` (captura), `link.py` (la página de un amigo cuenta la mano; `docs/conexion.md`), `service.py` y `server.py` (página local), `vision/` (lee la mesa).
- `agente/farol/web/`: la página, con módulos ES y sin compilar.
- `agente/farol/modelos/`: motor, plan y redes que se usan al jugar.
- `agente/entrenamiento/`: cómo se entrenaron las redes de visión.
- `herramientas/`: servidores y comprobaciones a mano (rutas pensadas para `/home/user/POKER`).

## Órdenes

```bash
cd motor && cargo test -p farol-core            # pruebas del motor
bash scripts/compilar_motor.sh                  # motor a WebAssembly (necesita wasm-opt, de npm binaryen)
cd agente && .venv/bin/python -m pytest -q      # pruebas del programa (Python 3.13, ver pyproject.toml)
python3 herramientas/servir.py                  # página sin programa, en 127.0.0.1:8123
agente/.venv/bin/python herramientas/servidor_falso.py   # página con una partida simulada, en :8788
agente/.venv/bin/python herramientas/pagina_amigo.py     # Farol en :8788 y una página de amigo de mentira en :8790
```

## Costumbres

- Nombres del código en inglés; comentarios, documentación e interfaz en español llano.
- Nada para esquivar detecciones ni ocultar que juega un agente. El README lleva una nota de juego limpio.
- Solo fuentes legales; no se guardan en el repositorio artículos ni libros ajenos.
