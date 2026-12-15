"""Métricas do servidor. Cada cliente tem um registro independente, sem identificadores nem conteúdo."""

import math

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class Metricas:
    def __init__(self):
        r = self.registro = CollectorRegistry()
        self.documentos = Counter("lince_documentos", "Documentos finalizados", ["estado", "formato"], registry=r)
        self.fila = Gauge("lince_na_fila", "Documentos aguardando leitura", registry=r)
        self.retidos = Gauge("lince_retidos_bytes", "Bytes retidos na cota do cliente", registry=r)
        self.limites = Counter("lince_limites", "Respostas HTTP 429", registry=r)
        faixas = (0.01, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 3600)
        self.espera = Histogram(
            "lince_espera_segundos", "Tempo de espera na fila de leitura", buckets=faixas, registry=r
        )
        self.tempo = Histogram(
            "lince_leitura_segundos", "Tempo de processamento do documento", buckets=faixas, registry=r
        )
        self.pendentes = Counter("lince_pendencias", "Pendências nas leituras e preparos", registry=r)
        self.visao = Counter("lince_ia", "Leituras do provedor com uso registrado", registry=r)
        self.cache = Counter("lince_cache", "Leituras atendidas pelo cache", registry=r)
        self.custo = Counter("lince_custo_usd", "Custo em dólares informado pelo provedor", registry=r)
        self.sem_preco = Counter("lince_sem_preco", "Leituras sem custo informado pelo provedor", registry=r)

    def concluir(self, estado, formato, segundos, resultado):
        self.documentos.labels(estado=estado, formato=formato).inc()
        self.tempo.observe(max(0, segundos))
        if resultado:
            cobertura = resultado.get("cobertura", resultado)
            self.pendentes.inc(len(cobertura.get("pendentes", [])))
            for uso in resultado.get("uso", []):
                if uso.get("cache"):
                    self.cache.inc()
                    continue
                self.visao.inc()
                preco = uso.get("custo_usd")
                if isinstance(preco, (int, float)) and math.isfinite(preco) and preco >= 0:
                    self.custo.inc(preco)
                else:
                    self.sem_preco.inc()

    def exportar(self, retidos):
        self.retidos.set(retidos)
        return generate_latest(self.registro)
