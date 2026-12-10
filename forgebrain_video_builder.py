#!/usr/bin/env python3
"""Compatibilidade: mantém o comando antigo funcionando.

    python forgebrain_video_builder.py episodes/episodio_criptografia_ia.json

A interface recomendada agora é:  streamlit run app.py
"""

from forgebrain.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
