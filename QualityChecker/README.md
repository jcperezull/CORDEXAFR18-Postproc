# CORDEX QC 1.0

Herramienta de solo lectura para resultados organizados como BASE/frecuencia/variable/versión/*.nc. Python 3.9+. El CSV original se conserva sin modificar; revisar sus líneas dañadas antes de usar QC1. Los límites adicionales son orientativos, no oficiales.

## Instalación

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

QC0 no necesita dependencias externas.

## Ejecución

```bash
python cordex_qc.py --base /ruta/output --frequency 1hr --start 1970-01 --end 2014-12 --level 0 --report reports/1hr_qc0.json
python cordex_qc.py --base /ruta/output --frequency 1hr --start 1970-01 --end 2014-12 --level 1 --report reports/1hr_qc1.json
python cordex_qc.py --base /ruta/output --frequency 1hr --start 1970-01 --end 2014-12 --level 2 --workers 2 --no-escalate --report reports/1hr_qc2.json
python cordex_qc.py --base /ruta/output --frequency fx --level 2 --report reports/fx.json
```

- QC0: un fichero por mes (fx: uno por variable), nombres con sufijo YYYYMM[DD[HH[MM]]][-fecha].nc, detección de ausencia, duplicados, cero bytes. No admite ficheros que abarquen varios meses ni intervalos que terminen en el mes siguiente; adaptar `file_month` si esa es la convención real.
- QC1: apertura, variable, atributos, coordenadas aproximadas, tiempo (cantidad, paso y mes), referencia a bounds. No es un validador CF/CORDEX completo; no comprueba valores de bounds ni todos los atributos ni equivalencia semántica de dimensiones/unidades. Meses completos únicamente.
- QC2: 8/5/3 instantes estratificados para 1hr/6hr/day, todos para mon/fx; tiles espaciales según chunking cuando es posible. Estadísticos en línea y límites. Ante anomalías físicas, escala a lectura completa salvo `--no-escalate`. No incluye aún comparación entre variables, series de puntos ni auditoría aleatoria de QC3. QC3 manual con `--level 3` recorre todos los datos.
- SQLite: caché por ruta, tamaño, mtime, configuración y nivel; no se reutiliza entre niveles. `--force` ignora caché. Mantener DB en almacenamiento local fiable, no compartir entre trabajos; solo el proceso principal escribe. El informe JSON incluye los meses y estados, muestras y anomalías. WARNING no provoca salida 1; ERROR/MISSING/DUPLICATE/PENDING sí. El código 2 indica argumentos inválidos.
- `--min-age 300` (por defecto) evita archivos recién modificados; no garantiza que estén cerrados. Ejecutar sobre meses finalizados. Se verifica tamaño y mtime después de la lectura. `--block-mb 32` es un presupuesto orientativo de arrays de trabajo, no límite de RSS ni de caché HDF5. `--samples` modifica número de instantes. `--version`, `--csv`, `--limits`, `--db` permiten personalizar rutas.
- Campos constantes o completamente enmascarados pueden ser legítimos; se marcan como advertencias. NaN no enmascarados e infinitos son errores. Límites no configurados no se inventan; límites se omiten cuando unidades no coinciden. El muestreo no prueba integridad total y el coste real depende de compresión y chunking.

## SLURM

Desde la raíz del proyecto con el entorno activado:

```bash
sbatch jobs/run_qc.slurm --base /ruta/output --frequency 1hr --start 2000-01 --end 2000-12 --level 2 --no-escalate --report reports/1hr_2000.json
```

Ajustar partición, tiempo, memoria y rutas según el HPC. Probar primero 1-2 procesos y un mes; medir antes de aumentar concurrencia NFS. No ejecutar trabajos simultáneos con el mismo informe o DB.

## Pruebas

En el entorno de creación pasaron las pruebas de fechas y QC0. La prueba sintética de QC3 quedó omitida porque netCDF4 no estaba instalado y no se pudo descargar. Ejecutarla en el HPC antes de utilizar QC1–QC3 en producción.
