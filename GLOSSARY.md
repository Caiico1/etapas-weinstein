# Glosario

Términos del dominio con nombre propio en el código. Las revisiones de arquitectura los usan para nombrar módulos.

## Simulador de pools

**Nivel de comisiones**: cuánto cobra hoy un pool por unidad de liquidez frente a la media de su histórico. Se mide con una ventana (90 días por defecto) o, a plazos de hasta 30 días, con la media exponencial de 14 días sobre días de pico recortados.

**Escala de comisiones**: el factor único por el que se multiplican las comisiones del histórico en los escenarios de un plazo. Es nivel de comisiones × `AJUSTE_COMISIONES` × corrección por plazo (y `RECORTE_AJUSTE` cuando se recorta). Solo la calcula el módulo de nivel de comisiones; nadie más multiplica sus partes.

**Política de nivel**: la regla con la que se mide el nivel de comisiones (ventana, vida media de la exponencial, k del recorte, umbral de pico). La de por defecto es la validada; los estudios de `tools/` pasan la suya.
