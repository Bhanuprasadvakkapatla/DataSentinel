"""Bounded Kafka micro-batches with a per-partition, per-offset identity."""
import argparse
import csv
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import re
import time

LIMIT_BYTES = 850_000
LIMIT_ROWS = 5_000
KEYS = ("orders", "customers", "reference_orders", "reference_customers")


def payload(raw, source, topic, partition, offset):
    if not isinstance(raw, bytes) or len(raw) > LIMIT_BYTES:
        raise ValueError("Kafka value missing or exceeds size limit")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,16}", source) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", topic):
        raise ValueError("Use a short source label and topic name")
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict) or set(obj) != set(KEYS) | {"currency","reference_currency"}:
        raise ValueError("Expected four CSVs and two currencies")
    for key in KEYS:
        if not isinstance(obj[key], str):
            raise ValueError("Expected CSV text")
        reader = csv.reader(io.StringIO(obj[key], newline=""), strict=True)
        count = sum(1 for _ in reader) - 1
        if not 1 <= count <= LIMIT_ROWS:
            raise ValueError(f"{key} requires 1 to {LIMIT_ROWS} rows")
    for key in ("currency", "reference_currency"):
        if obj[key] not in ("USD","GBP","EUR"):
            raise ValueError("Unsupported currency")
    return dict(obj, scenario="custom", dataset=f"kafka:{source}:{topic}", batch_id=f"kafka-{source}-{topic}-{partition}-{offset}")


def send(data, port):
    client = HTTPConnection("127.0.0.1",port,timeout=45)
    try:
        client.request("POST","/api/runs",json.dumps(data),{"Content-Type":"application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"DataSentinel returned {response.status}. Offset not committed.")
        state = json.loads(response.read())
        for run in state["runs"]:
            if run.get("batch_id")==data["batch_id"] and run.get("dataset")==data["dataset"]:
                return run["status"]
        raise RuntimeError("Missing batch acknowledgement")
    finally:
        client.close()


def process(consumer, message, source, port):
    data = payload(message.value(),source,message.topic(),message.partition(),message.offset())
    status = send(data,port)
    committed = consumer.commit(message=message,asynchronous=False)
    if not committed or any(p.error is not None for p in committed):
        raise RuntimeError("Offset not confirmed, restart to retry")
    return data["batch_id"], status


def demo():
    orders="order_id,customer_id,amount_cents\nK1,C1,1000\nK2,C2,2000\n"
    customers="customer_id,region\nC1,East\nC2,West\n"
    for body in (orders,orders.replace("C2","C2 "),orders.replace("K2,C2,2000\n","")):
        yield dict(orders=body,customers=customers,reference_orders=orders,
                   reference_customers=customers,currency="USD",reference_currency="USD")


def main():
    from confluent_kafka import Consumer, Producer, KafkaException
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=["produce","consume"])
    cli.add_argument("--bootstrap",default="127.0.0.1:9092")
    cli.add_argument("--topic",default="sentinel-v2")
    cli.add_argument("--group",default="sentinel-bridge")
    cli.add_argument("--source",default="local")
    cli.add_argument("--port",type=int,default=8000)
    cli.add_argument("--limit",type=int,default=0,help="Stop after N messages, 0 for continuous consumption")
    cli.add_argument("--idle",type=int,default=0,help="Timeout after N idle seconds, 0 to wait indefinitely")
    cli.add_argument("--files",type=Path,nargs="+",help="One JSON envelope file per message in producer mode")
    args=cli.parse_args()
    if args.mode=="produce":
        producer=Producer({"bootstrap.servers":args.bootstrap,"enable.idempotence":True,"message.timeout.ms":20000})
        batches=(p.read_bytes() for p in args.files) if args.files else (json.dumps(d).encode() for d in demo())
        errors=[]
        def delivery(err,msg):
            if err:
                errors.append(str(err))
            else:
                print("Delivered",msg.topic(),msg.partition(),msg.offset())
        for raw in batches:
            payload(raw,args.source,args.topic,0,0)
            producer.produce(args.topic,value=raw,key=args.source,on_delivery=delivery)
            producer.poll(0)
        if producer.flush(30) or errors:
            raise RuntimeError(f"Kafka delivery incomplete {errors}")
        return
    consumer=Consumer({"bootstrap.servers":args.bootstrap,"group.id":args.group,
                       "enable.auto.commit":False,"enable.auto.offset.store":False,
                       "auto.offset.reset":"earliest","isolation.level":"read_committed"})
    consumer.subscribe([args.topic])
    last=time.monotonic()
    n=0
    try:
        while not args.limit or n<args.limit:
            msg=consumer.poll(1)
            if msg is None:
                if args.idle and time.monotonic()-last >= args.idle:
                    raise TimeoutError("Idle deadline reached")
                continue
            if msg.error():
                raise KafkaException(msg.error())
            try:
                print(*process(consumer,msg,args.source,args.port),flush=True)
            except Exception as exc:
                raise RuntimeError(f"Stopped at {msg.topic()}:{msg.partition()}:{msg.offset()}") from exc
            n+=1
            last=time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        consumer.close()


if __name__=="__main__":
    main()
