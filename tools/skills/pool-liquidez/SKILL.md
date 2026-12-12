---
name: pool-liquidez
description: Liquidez concentrada en Uniswap v3 y v4 para un par (ETH/USDC, BTC/USDC, ETH/BTC...) o una temática (oro tokenizado, bitcoin, ether). Decide en dos pasos —si la etapa permite abrir y si es rentable— y responde abrir, abrir con precaución o vigilar. Da una respuesta corta y el mejor pool (red, versión, comisión, dirección y enlace), el ciclo, el rango mínimo y máximo, el depósito de cada token, el stop-loss y el neto estimado. Incluye las comisiones reales en 24 h, 7 y 30 días, cuántos días aguanta el rango, por qué lado sale y el resultado sin tocar frente a reajustar; con una temática, clasifica todos sus pools por TVL, volumen y APR. También sigue una posición abierta. Úsala cuando el usuario pregunte qué pool es el más rentable, qué rango poner, dónde aportar liquidez con un par o un activo, cuánto depositar, si abrir ahora, si un APR visto en otro sitio es real o cómo va su posición, aunque no diga «pool». Si no dice par ni activo, usa pool-cribado.
---

# Oportunidades de liquidez concentrada para un par

Todo el cálculo lo hace el programa incluido en esta habilidad (`scripts/pool.py`, con el código
en `scripts/etapas/`). Tu trabajo es ejecutarlo y presentar el resultado **sin cambiar ni inventar
ningún número**: cada cifra sale de datos verificados (pools comprobados en la blockchain, fórmula
de comisiones contrastada con las comisiones realmente cobradas, método del rango validado fuera de
muestra). Si tú calcularas o redondearas algo por tu cuenta, el usuario perdería esa garantía.

## Pasos

1. **Par y capital.** Toma el par del mensaje (ETH/USDC, WBTC/USDC, ETH/BTC, LINK/ETH...)
   y el capital en dólares. Si no da capital, usa **5000**. Si en lugar de un par nombra un **activo o
   temática** («oro tokenizado», «oro», «gold», «bitcoin», «ether»), pásalo tal cual en lugar del par
   (`oro`, `bitcoin`, `ether`): el programa busca todos los pools de esa temática. Si no da par ni
   temática y quiere que le digas cuáles merecen la pena, usa la habilidad **pool-cribado**; si no,
   pregúntalo. Si pregunta por una posición que **ya tiene abierta**, ve a «Seguimiento de una
   posición abierta».
2. **Ejecuta** el programa con la ruta de esta habilidad (tarda de 1 a 5 minutos, porque consulta
   la blockchain, Binance y GeckoTerminal respetando sus límites gratuitos):

   ```bash
   python <carpeta de esta habilidad>/scripts/pool.py ETH/USDC --capital 5000
   python <carpeta de esta habilidad>/scripts/pool.py oro --capital 1000
   ```

   - Con `--json` obtienes los mismos datos estructurados, útil para responder a preguntas concretas.
   - Si el usuario pide una red concreta («en Base»), añade `--red base` (admite varias separadas por
     comas: ethereum, base, arbitrum).
   - Si dice que faltan librerías, instálalas (`pip install ccxt pandas numpy`) y vuelve a ejecutar.
   - Si falla por falta de conexión a Internet (en el chat de Claude, el entorno de código puede
     tener la red limitada), díselo al usuario: la habilidad necesita acceso a
     `data-api.binance.vision`, `api.binance.com`, `*.publicnode.com`,
     `api.geckoterminal.com` y los nodos con histórico `eth.drpc.org`, `mainnet.base.org`,
     `base.drpc.org` y `arbitrum-one.public.blastapi.io`. Funciona siempre en Claude Code, en su ordenador.
3. **Presenta el resultado** en español, siempre en **dos pasos** y en este orden (es la misma
   lógica de toda la herramienta, para abrir, reajustar o salir):
   - **Paso 1 · ¿La etapa permite abrir?** Copia la línea «Paso 1» (campo `paso1_etapa` con `--json`):
     cada ciclo es «apta» o «precaución». Solo la etapa 2 (alcista) en semanal o mensual da
     «precaución»: en el histórico fue la más floja para un rango, y su pérdida frente a mantener ya
     se estima solo con los ciclos pasados en esa etapa. Ninguna etapa impide abrir por sí sola: no
     digas que la etapa 4 (bajista) veta un pool, porque se midió y no rinde peor.
   - **Paso 1 · ¿Es buen momento? (timing con la media de 20, «Barrio Sésamo»)** Copia la línea
     «Paso 1 · ¿Es buen momento…?» (campo `paso1_timing` con `--json`): por cada ciclo, la distancia del
     precio a la **SMA20** de su marco (diaria, semanal, mensual) en ATR y en %, con la zona **cerca**
     (< 1 ATR), **a media distancia** (1-2 ATR) o **lejos** (≥ 2 ATR). Regla de la fuente (Píldora 3 de
     La Semana del Trading Rentable): las **aperturas** se hacen en el entorno de la media de 20 y los
     **cierres** lejos de ella; si está lejos, mantenerse al margen aunque otros lo recomienden. En un
     pool, abrir y **reajustar** son aperturas: si el ciclo está «lejos», la decisión es **vigilar
     (MANTENERSE AL MARGEN / NO ENTRAR)** aunque sea rentable, y la salida dice a qué SMA20 esperar.
     Dilo con la fila «Paso 1 · Timing» del checklist (OPERACIÓN VÁLIDA o MANTENERSE AL MARGEN) y una
     frase llana: «abre cuando el precio esté junto a la media de 20; así no persigues al mercado».
     Está validado en el histórico del método (abrir a ≥ 2 ATR dejó el precio menos tiempo dentro y más
     pérdida frente a mantener; hasta 2 ATR no hubo diferencia), así que no lo presentes como opinión.
     La fuente no habla de stop-loss, apalancamiento ni otras medias: el stop y el resto salen del
     método de la herramienta, no de Barrio Sésamo; no los atribuyas a la fuente.
   - **Paso 2 · ¿Es rentable?** Copia la línea «Paso 2» con su neto, o el motivo si no lo es.
   - **Decisión** (campo `decision`): **abrir** (apta y rentable), **abrir con precaución** (rentable
     con la etapa en precaución) o **vigilar** (no rentable). En «vigilar», di cuántas veces las
     comisiones de hoy harían falta, tal como lo da la salida, y que puede dejarlo en
     `oportunidades.txt` para que la rutina avise si cambia.
   - Sigue con el resto de la **«Respuesta corta»** de la salida (campo `respuesta_corta` con
     `--json`), con sus cifras tal cual: el pool, el APR de comisiones con el precio
     dentro del rango en 24 h → 7 d → 30 d y la semana floja, cuántos días aguanta el rango y por qué
     lado sale, y el resultado **sin tocar** frente a **reajustando**. Si hay pool recomendado,
     copia completa su **dirección** (en v4, el identificador) de la línea «Dirección del pool»
     (campo `direccion` con `--json`), sin acortarla. Deja claro que el APR de
     comisiones (lo que enseñan los agregadores) no es la rentabilidad: el neto descuenta la pérdida
     frente a mantener los tokens. Si la salida avisa de que el dato de 24 h está inflado, o de
     **comisiones a la baja / por encima de lo habitual** (último mes frente a los 5 anteriores), dilo:
     un backtest de una época de más comisiones sobrestima lo que el pool paga hoy.
   - Con una **temática**: la respuesta corta dice qué par da el mejor neto y, si es otro, qué pool
     paga más comisiones y cuál es su neto. Después resume la **clasificación rápida** (pool, TVL,
     volumen de 24 h y APR del pool en 24 h, 7 y 30 días) y di en qué redes se ha buscado (la salida
     dice dónde no hay tokens verificados de esa temática). Los pares entre dos tokens del mismo
     activo (XAUt/PAXG, marcados con ¹) solo se clasifican. Luego, de cada par analizado, lo mismo
     que con un par (propuesta o «mejor esperar», checklist...), sin repetir lo que ya está arriba.
   - Si el usuario trae una cifra de otra herramienta (por ejemplo, un APR del 21 %), compárala con
     las ventanas de 24 h, 7 y 30 días y con el neto: explica qué cuenta cada una.
   - La fila **«Rinde más que depositar los mismos tokens en Aave»** es un veto: la posición tiene
     que rendir, con margen, más que depositar en Aave V3 esos tokens en su proporción. Si no hay
     propuesta, di cuánto rinde el USDC en Aave en la red indicada (capital parado).
   - La tabla **«Comisiones, permanencia en el rango y estrategias»** da, para la mejor combinación
     de cada ciclo, esas mismas cifras: úsala si pregunta por otro ciclo o por dejarlo sin tocar.
   - Si hay **propuestas** (una o dos): para cada una, el pool (Uniswap **v3 o v4**, red, par,
     comisión y dirección o identificador), la **URL del pool en Uniswap** escrita completa y tal cual
     la da la línea «Abrir el pool en Uniswap» (campo `enlace_dex` con `--json`), el **mínimo y el máximo** a introducir (y los invertidos si el par no tiene estable), el
     **depósito** de cada token para su capital, la etapa (paso 1), el comportamiento histórico
     del método y la estimación neta por ciclo, con y sin margen de seguridad. Copia los números tal cual.
   - De cada propuesta, además: el **fondeo** (tener USDC en esa red; cuánto hay que cambiar para
     abrir, su coste y el neto del primer ciclo), los **escenarios sin comisiones** frente a USDC (qué
     pasa en dólares si el precio toca el mínimo o el máximo) y el **stop-loss** (precio, pérdida en
     dólares si salta y cuántas veces saltó en el histórico), y la **pérdida máxima y tiempo de
     cobertura**: cuánto se pierde en total si salta el stop (frente a USDC, con el cambio de tokens al
     abrir, el gas y volver a USDC) y en cuántos días de comisiones esperadas se recupera. Da siempre las
     tres cosas juntas: precio del stop, pérdida máxima en $ y % del capital, y días para recuperarla.
     Entre las combinaciones que pasan los dos pasos, la propuesta 1 es la de **menor periodo de
     recuperación** (no la de mayor neto anual); dilo si la de más neto es otra. Uniswap no tiene stop-loss nativo:
     alerta de precio y cierre a mano, o una automatización de salida.
   - Si **no hay propuesta** (decisión «vigilar»), dilo claramente con el motivo que da la salida: poca
     liquidez, comisiones que no compensan la pérdida frente a mantener los tokens o que rinde menos
     que Aave. «Vigilar» es una respuesta válida y frecuente: en Uniswap v3, cerca de la mitad de los proveedores
     de liquidez pierden frente a mantener. Da también la regla de **capital parado** que muestra la
     salida (mantener USDC en la red del pool mejor situado).
   - Muestra el **checklist** de cada propuesta (o, si no hay ninguna, el de la mejor combinación de
     cada ciclo) tal cual lo da el programa, con sus ✅ ⚠️ ❌, el dato de cada fila y la lectura
     final. No lo rellenes ni lo corrijas tú. Las filas «Paso 1 · Etapa» y «Paso 2 · Rentabilidad»
     son los dos pasos. Un ❌ es un veto; un ⚠️ es un aviso: coméntalos, sobre todo «comisiones
     estimadas por volumen» y la etapa en precaución. Que todo esté en verde
     significa que la combinación encaja en el método, no que vaya a salir bien: dilo así.
   - Los bloques **Eficiencia** (volumen/TVL > 1; comisiones del pool ≥ 0,1 % diario del TVL) y
     **Riesgo** (protocolo consolidado, respaldo de la estable, tokens custodiados o puenteados) son
     solo avisos: nunca vetan, porque las comisiones reales y el neto ya miden la rentabilidad, y un
     volumen/TVL alto suele venir de volatilidad. Comenta los ⚠️ de tokens custodiados (WBTC, cbBTC, oro tokenizado).
   - Si ayuda a entender la elección, resume en una frase la tabla de combinaciones evaluadas. En esa
     tabla, «IL/ciclo» es la pérdida impermanente (resultado esperado frente a mantener los tokens),
     «Swap/ciclo» el cambio de tokens esperado al reajustar, y
     Neto/ciclo = Comisiones/ciclo + IL/ciclo − Gas/reajuste − Swap/ciclo.
   - Recuerda qué pasa si el precio sale del rango (la posición queda 100 % en uno de los tokens y
     deja de cobrar comisiones) y cuándo volver a consultar: al cerrar la vela del ciclo propuesto o
     si el precio sale del rango.
4. **Errores.** Si el programa devuelve un error (par no admitido, sin datos), muéstralo tal cual con
   la lista de símbolos disponibles. No intentes calcular el rango por otro camino.

## Seguimiento de una posición abierta

Si el usuario pregunta cómo va una posición que ya tiene en Uniswap (v3 o v4, Ethereum, Base o
Arbitrum), pídele el **número de la posición** o la **URL** de app.uniswap.org
(`.../positions/v4/base/12345`), el **capital** que puso y el **precio** del par al abrirla, y ejecuta:

```bash
python <carpeta de esta habilidad>/scripts/seguimiento.py https://app.uniswap.org/positions/v4/base/12345 --capital 4500 --precio 2650 --ciclo semanal
python <carpeta de esta habilidad>/scripts/seguimiento.py base 12345 --v4 --capital 4500 --precio 2650 --cobradas 12.5 --ciclo mensual
```

**Cuándo salir (media de 20, «Barrio Sésamo»).** Pregunta (o deduce de lo que diga) el **ciclo** de la
posición y pásalo con `--ciclo semanal|mensual|diario` (si no lo sabe, semanal). La salida incluye la
línea «Salida (media de 20, ciclo …)» (campo `today.salida` con `--json`): **SALIR** si el precio está a
2 ATR o más de la SMA20 de ese ciclo («los cierres se realizan lejos de la media de 20»): cerrar o
recoger, y no reabrir ni reajustar hasta que vuelva a su entorno; o **MANTENER**, con los **precios a
los que saltaría la salida**. Da siempre esos dos precios: son el nivel que hay que vigilar. Si es
SALIR, la acción del día empieza por «Salir» aunque los dos pasos digan otra cosa: manda la regla de
cierre. Las posiciones de `posiciones.txt` (rutina) llevan la misma señal, con el ciclo leído de la
nota, y avisan por correo el día que salta.

**Cuándo salir (Power4 + IL; regla adoptada el 9-dic-2026).** En pools frente a un estable hay una
segunda salida, que tiene en cuenta que salir hace permanente el IL. Se decide **una sola vez**, en la vela
semanal cerrada en que el activo **pasa a E3 o E4** por primera vez después de abrir: si en ese momento el
**IL de la posición (sin comisiones) es peor que −5 %**, cerrar a USDC (**SALIR**); si no, **MANTENER**, y
la etapa ya no vuelve a decidir la salida de esa posición. Pide la **fecha de apertura**
(`--apertura AAAA-MM-DD`) y el precio de entrada (`--precio`; si falta, se usa el cierre semanal de la
apertura). Sin datos para medir el IL sale **REVISAR**. Línea «Salida (Power4, semanal)» (campo
`today.salida_p4` con `--json`); si es SALIR, la acción del día empieza por «Salir (Power4)». No hay
stop por precio. Validada con MetaProDB (9 pools v3 de ETH y BTC contra USDC, ±30 %, 1.568 aperturas de
180 días): mediana +9,4 %, media +3,2 %, peor 10 % −19 %, frente a no tocar (+10,2 %, +2,4 %, −29 %) y a
salir siempre en E3/E4 (+2,4 %, +1,3 %, −16 %). Con IL grande, esperar a que «volviera» fue lo peor
(peor 10 % −44 %); vigilar el IL en las semanas siguientes salió peor. El umbral sale de esos datos. Entre
dos volátiles (ETH/BTC) no se aplica. El informe de /pool la recuerda, y las posiciones de
`posiciones.txt` la llevan con la fecha y la entrada («entrada 2650») leídas de la nota.

Presenta el estado (dentro o fuera del rango), los tokens y su valor, las comisiones pendientes y la
tabla: variación de la posición sin comisiones, comisiones, resultado frente a dejarlo en USDC y
frente a mantener los dos tokens, con la lectura final («las comisiones compensan» o no). Las
comisiones ya cobradas antes solo cuentan si las indica con `--cobradas`. Solo lee datos públicos de
la blockchain: no necesita su cartera.

La lectura termina con **qué hacer hoy**, con los mismos dos pasos que para abrir (el programa
analiza el par en la red de la posición; tarda 1-3 minutos, `--sin-hoy` lo omite): **mantener**
(dentro y hoy se volvería a abrir), **mantener sin reajustar si sale** (dentro, pero hoy no se
abriría), **reajustar** al rango que da (fuera y hoy sí se abriría) o **no reajustar** (fuera y hoy no
se abriría: cerrar o quedarse con el token según su stop-loss). Cópiala tal cual con su paso 1.

Recuerda que **reajustar** es una apertura: solo se reajusta con el precio en el entorno de la media
de 20 (ver «Cuándo salir»).

Después viene **añadir o quitar liquidez** en la misma posición, sin cambiar el rango (campo
`liquidez` con `--json`). Cópialo tal cual:
- **Puedes añadir**: está dentro del rango y hoy se abriría en este mismo pool con un rango parecido.
  Da la proporción de cada token y el mínimo que hay que añadir de una vez para que el gas no pase
  del 2 %.
- **No añadir aquí**: hoy el mejor sitio es otro pool, o el rango de hoy ya no se parece al de la
  posición. Si quiere poner más capital, que abra una posición nueva.
- **Quitar liquidez**: hoy no se abriría y la pérdida esperada en un ciclo más supera el gas de retirar.
- **Ni añadir ni quitar**: hoy no se abriría, pero retirar costaría más de lo que se espera perder.
- **Quitar toda la liquidez**: el precio ha cruzado el stop-loss y hoy no se abriría.

Recuérdale que cambiar el rango no es añadir ni quitar: hay que retirar la liquidez y crear una
posición nueva. Si añade o quita capital, el siguiente seguimiento necesita el capital total aportado.

## Contraste con el histórico (solo en el PC con MetaProDB)

Si existe `D:\MetaProDB\metapro.duckdb` (histórico hora a hora, desde el 17-oct-2024, de 168 pools
Uniswap v3 y v4 en Ethereum, Base y Arbitrum, leído de la blockchain), completa la respuesta con lo
que pasó de verdad. Si no existe (claude.ai en la web, otro equipo o el disco desconectado), omite
esta sección sin mencionarla.

- **Datos del pool propuesto**: con el MCP `metaprodb` (solo lectura), por ejemplo comisiones/TVL
  por mes en `metapro.pool_day_v`, o cuánto duró el precio dentro de un rango parecido.
- **Estrategia**: ofrece o lanza el backtest desde `C:\Users\javie\Proyectos\etapas-weinstein`:

```bash
python -m etapas.backtest "<dirección del pool>" --metodo 1w,1M --variantes --ventana 60 --paso 7
python -m etapas.backtest "<dirección del pool>" --ancho 10,20 --reajuste nunca,fuera --espera 24
```

  `--metodo` reproduce este mismo método ciclo a ciclo con los datos de cada fecha. Presenta la
  mediana, el peor 10 % y el resultado frente a mantener; es evidencia del pasado, no garantía.
- Si el pool no está en MetaProDB, dilo y ofrece añadirlo a
  `C:\Users\javie\Proyectos\metapro-db\pools\<red>.csv`. Detalle: `metapro-db\MANUAL.md`.

## Límites

- Las comisiones y el resultado neto son **estimaciones**: dependen del volumen y la liquidez del
  pool, que cambian cada día. Dilo así.
- No operes por el usuario ni le pidas su cartera o sus claves: él crea la posición en la aplicación
  del DEX con los números que le das.
- Termina recordando que es un análisis automatizado, no una recomendación de inversión.

## Qué cubre

- **Nunca propongas USDT** (ni USDT0, USDT.e o syrupUSDT): el usuario no puede utilizarlo en España. La
  herramienta ya lo excluye; si pide un par con USDT, dilo y ofrece el mismo par con USDC.

- Pares **activo / estable** (ETH, BTC, LINK, UNI, AAVE y ARB con USDC; `USD` = USDC) y
  **activo / activo** (ETH/BTC, LINK/ETH...). Admite `WETH`, `WBTC`, `cbBTC` y la
  estable delante (`USDC/ETH`).
- **Oro tokenizado**: XAUt (Tether) y PAXG (Paxos), en Ethereum (no hay tokens de oro verificados en
  Base ni Arbitrum). Pares `XAUT/USD`, `PAXG/USD` o la temática `oro`, que incluye también XAUt/PAXG
  en la clasificación. Las etapas de XAUt se calculan con el histórico de PAXG (mismo precio).
- **Temáticas**: `oro`, `bitcoin` (BTC/USD y ETH/BTC) y `ether` (ETH/USD y ETH/BTC).
- **Uniswap v3 y Uniswap v4** (pools sin hook), en Ethereum, Base y Arbitrum. No busca en Orca
  (Solana), así que un par sin pool en Uniswap (por ejemplo, los de SOL) devuelve «sin pools»: díselo
  tal cual. El ciclo diario no se propone en Ethereum por el coste del gas; los pools con menos de
  1 M$ de TVL se descartan.
- v3 y v4 son pools distintos. La URL de cada propuesta abre el pool exacto en app.uniswap.org; aun
  así, recuerda al usuario que al crear la posición compruebe la **versión** y la **comisión** de la
  propuesta (la aplicación propone v4 por defecto).
- No construyas tú la URL: usa la que da el programa. Si una propuesta no trae URL, dilo.
- Para volver a incluir Orca, basta con añadir `"orca"` a `FUENTES` en `scripts/etapas/descubrir.py`.
- Las comisiones salen de lo que pagó de verdad cada pool (dato de la blockchain, el menor entre 7 y
  30 días). Solo si no hay ese dato se estiman por volumen; la tabla lo indica en «Fuente». Si el
  volumen de GeckoTerminal no cuadra con lo cobrado on-chain, manda la blockchain (sale en «Avisos»).
- Permanencia en el rango y estrategia sin tocar: el rango del método abierto al cierre de cada ciclo
  pasado y dejado 30 días sin tocar, sobre velas diarias (días hasta salir, tiempo dentro, lado de
  salida y resultado frente a mantener).
- Cómo se decide y se calcula (resumen al final de la salida del programa): los dos pasos (etapa y
  rentabilidad, con la tabla de etapas medida en el histórico), etapa de Weinstein del par, rango del
  método ajustado a ticks, comprobación histórica sin ver el futuro, comisiones realmente pagadas por
  el pool, gas y cambio de tokens de un reajuste por ciclo, margen de seguridad del 25 % sobre la
  pérdida frente a mantener y stop-loss en el precio que el par no alcanzó en el 99 % de los ciclos
  pasados, como mucho un 10 % más allá del borde del rango (validado en el mismo histórico; corta la
  cola de pérdidas frente a USDC, no mejora la media).
