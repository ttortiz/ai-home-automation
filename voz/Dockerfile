FROM python:3.12-slim

WORKDIR /srv
# PyTorch só de CPU: bem menor, e o Mac não tem GPU para o Docker usar.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchaudio
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY voz ./voz

ENV VOZ_DADOS=/data HF_HOME=/data/hf
EXPOSE 8100
CMD ["uvicorn", "voz.main:app", "--host", "::", "--port", "8100"]
