# Entrenamiento de la visión

Farol no sabe qué app va a mirar, así que las redes de cartas aprenden con mesas inventadas: miles de
tapetes, barajas, letras, palos, dorsos y estorbos mezclados al azar. Para usar Farol no hace falta
nada de esto; los modelos ya vienen en `farol/modelos`.

## Repetirlo desde cero

Hacen falta unos 20 GB libres y, con dos hilos de procesador, unas dos horas. `DATOS` es una carpeta
vacía fuera del repositorio.

```bash
# Dos entornos aparte del programa: uno para dibujar los recursos y otro para entrenar.
python -m venv herramientas
herramientas/bin/pip install numpy pillow pyarrow resvg_py zstandard fonttools brotli playwright
conda create -p entorno -c conda-forge python=3.13 "pytorch=2.15=cpu_mkl*" onnx=1.24 onnxruntime pillow numpy

cd agente/entrenamiento
export PYTHONPATH=..
export CHROMIUM=/ruta/a/chromium          # solo para dibujar las barajas de KDE

herramientas/bin/python descargar.py DATOS                          # letras, barajas, palos y fondos
entorno/bin/python preparar.py DATOS --escenas 14000 --procesos 2   # datos de entrenamiento
entorno/bin/python preparar.py DATOS --escenas 4000 --procesos 2 --semilla 1
entorno/bin/python preparar.py DATOS --escenas 200 --procesos 1 --parte val
entorno/bin/python entrenar.py DATOS buscador --minutos 28          # dónde hay cartas
entorno/bin/python entrenar.py DATOS lector --minutos 30            # qué carta es
entorno/bin/python evaluar.py DATOS --calibrar                      # ajusta las probabilidades
entorno/bin/python exportar.py DATOS --salida ../farol/modelos
entorno/bin/python ocr.py ../farol/modelos                          # modelos que leen texto
```

Los pesos salen de imágenes ajenas, pero aquí no se guarda ninguna: `paquetes.txt` dice de dónde viene
cada cosa, con su versión.

## Medir

```bash
entorno/bin/python evaluar.py DATOS --escenas 25                    # barajas que no se han entrenado
python medir_mesa.py CARPETA --detalle                              # mesas enteras contra su JSON
```

- `recursos.py` reserva 23 barajas, varias letras y varios juegos de palos solo para medir.
- `pokerth.sh` abre PokerTH (Ubuntu, `apt install pokerth`) en una pantalla virtual y juega solo.
- `juegos_web.py` hace lo mismo con tres mesas web de otros autores y apunta lo que de verdad había.

Nada de esos programas se ha usado para entrenar. Si se corrige algo después de mirar unas capturas,
esas capturas dejan de servir para medir: hay que sacar otras nuevas.
