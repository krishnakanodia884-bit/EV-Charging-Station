PYTHON ?= python

.PHONY: setup data analytics api test snapshot all

setup:
	$(PYTHON) -m pip install -r requirements.lock

data:
	$(PYTHON) -m pipeline.00_audit
	$(PYTHON) -m pipeline.01_ingest_chargers
	$(PYTHON) -m pipeline.01b_clean_tata_benchmark
	$(PYTHON) -m pipeline.01c_vahan_rto_to_district
	$(PYTHON) -m pipeline.02_entity_resolution
	$(PYTHON) -m pipeline.03_spatial_join_h3
	$(PYTHON) -m pipeline.04_context_layers

analytics:
	$(PYTHON) -m pipeline.05_ev_disaggregation
	$(PYTHON) -m pipeline.06_gap_lenses
	$(PYTHON) -m pipeline.07_forecast
	$(PYTHON) -m pipeline.08_requirements
	$(PYTHON) -m pipeline.09_site_optimiser
	$(PYTHON) -m pipeline.10_validation
	$(PYTHON) -m pipeline.gen_docs
	$(PYTHON) -m pipeline.11_export_snapshot

api:
	$(PYTHON) -m uvicorn backend.main:app --host 0.0.0.0 --port 8000

test:
	$(PYTHON) -m unittest discover -s tests -p "test_*.py" -v

snapshot:
	$(PYTHON) -m pipeline.11_export_snapshot

all: data analytics test
