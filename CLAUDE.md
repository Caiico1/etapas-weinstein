# etapas-weinstein

## Preguntas sobre el código: primero el grafo

Si existe `graphify-out/graph.json`, en preguntas sobre cómo se conecta el código (qué depende de qué, qué se rompe si cambio algo, cómo llega A hasta B, dónde se hace algo que toca varios archivos):

- Consulta primero el grafo y abre después solo los archivos y líneas que señale:
  - `graphify query "<pregunta>" --budget 1500`
  - `graphify explain "<pieza>"`
  - `graphify path "<A>" "<B>"`
- Las conexiones `INFERRED` son deducciones: compruébalas en el código antes de darlas por ciertas.
- No leas enteros `graph.json` ni `graph.html`, ni `GRAPH_REPORT.md` salvo para una visión general.
- Si ya se sabe qué archivo mirar, o es un dato o error puntual, ve directo al archivo.

Después de cambiar código, ejecuta `graphify update .` (local, sin modelo). Si el grafo no existe en este equipo, sigue con la búsqueda normal.

Las preguntas sobre pools, Aave o posiciones no usan el grafo: van con sus skills y sus datos.
