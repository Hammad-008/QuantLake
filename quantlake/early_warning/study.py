"""Run the experiment explicitly. All study outputs live outside the source warehouse."""
from contextlib import contextmanager
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import tempfile

import joblib
import numpy as np
import pandas as pd
import torch
from threadpoolctl import threadpool_limits

from .classical import train_classical
from .neural import historical_graph, train_net
from .panel import CONTEXT, PANEL_SQL, SYMBOLS, load_panel, make_folds, standardize
from .patterns import mine
from .scoring import calibrate_and_score, paired_comparisons, summarize_predictions


CLASSICAL = (
    ("prevalence","own",False),("logistic","own",False),("logistic","own",True),
    ("lightgbm","own",False),("lightgbm","own",True),("lightgbm","own_btc",True),
    ("lightgbm","all",False),("lightgbm","all",True),
)
NETWORKS = (("tcn","own"),("tcn","own_btc"),("tcn","all"),("gnn","all"))


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda:handle.read(1024*1024),b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path,value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False),encoding="utf-8")


@contextmanager
def publish_directory(destination):
    """Stage on the same filesystem. Only a fully written directory is eligible for reuse."""
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix=".pending-") as staging:
        pending = Path(staging)/"result"
        pending.mkdir()
        yield pending
        (pending/"COMPLETE").write_text("complete\n",encoding="utf-8")
        try:
            os.rename(pending,destination)
        except OSError:
            if not (destination/"COMPLETE").is_file():
                raise


def run_study(snapshot,output,*,folds=1,seeds=(42,),epochs=30,device="auto",test_start=None):
    snapshot = Path(snapshot).expanduser().resolve(strict=True)
    if not seeds or any(s<0 or s>=2**32 for s in seeds) or len(set(seeds))!=len(seeds):
        raise ValueError("Provide distinct, nonnegative 32-bit seeds.")
    if epochs<1 or folds<1:
        raise ValueError("Set epochs and folds to positive numbers.")
    if device not in ("auto","cpu","cuda"):
        raise ValueError("Set device to auto, cpu or cuda.")
    if device=="auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device=="cuda" and not torch.cuda.is_available():
        raise ValueError("A CUDA GPU was requested. Select a GPU Colab runtime or explicitly choose cpu.")
    versions = {name:importlib.metadata.version(name) for name in (
        "duckdb","numpy","pandas","scipy","lightgbm","scikit-learn","torch","pyarrow","joblib")}
    sources = sorted(Path(__file__).parent.glob("*.py"))+[PANEL_SQL]
    config = dict(snapshot_sha256=file_digest(snapshot),source_sha256={p.name:file_digest(p) for p in sources},
                  symbols=list(SYMBOLS),context=list(CONTEXT),folds=folds,seeds=list(seeds),epochs=epochs,
                  test_start=test_start,device=device,versions=versions,python=platform.python_version(),
                  accelerator=torch.cuda.get_device_name() if device=="cuda" else "CPU",
                  cuda_version=torch.version.cuda)
    run_id = hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:20]
    root = Path(output).expanduser().resolve()/run_id
    root.mkdir(parents=True,exist_ok=True)
    if (root/"summary"/"COMPLETE").exists():
        print(f"Using the completed study at {root}",flush=True)
        return root
    panel = load_panel(snapshot)
    calendar = list(make_folds(panel,folds,test_start))
    if not (root/"inputs"/"COMPLETE").exists():
        with publish_directory(root/"inputs") as path:
            write_json(path/"manifest.json",dict(**config,coverage=panel.coverage))
    print(f"Study {run_id} | {len(panel.hours):,} synchronized hours | {device} | {root}",flush=True)
    torch.set_num_threads(min(2,os.cpu_count() or 1))
    prediction_files, pattern_files = [], []
    with threadpool_limits(limits=2):
        for number,indices in enumerate(calendar,1):
            fold_path = root/f"fold-{number}"
            fold_path.mkdir(exist_ok=True)
            train = indices["train"]
            y,rules,thresholds,candidates,stability = mine(panel,indices)
            minute,xmean,xscale = standardize(panel.minute,train,(0,3))
            ctx,cmean,cscale = standardize(panel.context,train,(0,))
            arrays = minute,ctx,rules
            graph = historical_graph(panel.context[train,:,6])
            design = fold_path/"design"
            if not (design/"COMPLETE").exists():
                with publish_directory(design) as path:
                    thresholds.to_csv(path/"thresholds.csv")
                    candidates.to_csv(path/"candidate_rules.csv",index=False)
                    stability.to_csv(path/"rule_stability.csv",index=False)
                    pd.DataFrame(graph,index=SYMBOLS,columns=SYMBOLS).to_csv(path/"graph.csv",index_label="receiving_coin")
                    np.savez(path/"scaling.npz",minute_mean=xmean,minute_scale=xscale,
                             context_mean=cmean,context_scale=cscale)
                    parts = pd.concat([pd.DataFrame(dict(part=k,hour=panel.hours[v],
                        decision_ts=panel.decisions[v],target_start=panel.starts[v],target_end=panel.ends[v]))
                        for k,v in indices.items()],ignore_index=True)
                    parts.to_parquet(path/"fold_times.parquet",index=False)
            pattern_files.append((number,design/"rule_stability.csv"))
            trials = [(m,s,r,None) for m,s,r in CLASSICAL]
            trials.extend((m,s,True,seed) for m,s in NETWORKS for seed in seeds)
            for model,scope,use_rules,seed in trials:
                variant = "prevalence" if model=="prevalence" else f"{model}-{scope}"+("-rules" if use_rules else "")
                tag = "fixed" if seed is None else str(seed)
                destination = fold_path/f"{variant}-{tag}"
                prediction_files.append(destination/"predictions.parquet")
                if (destination/"COMPLETE").exists():
                    print(f"  Reusing fold {number} {variant} {tag}",flush=True)
                    continue
                print(f"  Training fold {number} {variant} {tag}",flush=True)
                with publish_directory(destination) as path:
                    if seed is None:
                        scores,models = train_classical(model,scope,use_rules,arrays,y,indices)
                        joblib.dump(models,path/"models.joblib",compress=3)
                    else:
                        scores,checkpoint = train_net(model.upper(),scope,arrays,y,indices,graph,
                                                      seed,torch.device(device),epochs)
                        torch.save(checkpoint,path/"weights.pt")
                    pred,calibration = calibrate_and_score(panel,y,indices,scores,variant,number,tag)
                    pred.to_parquet(path/"predictions.parquet",index=False)
                    calibration.to_csv(path/"calibration.csv",index=False)
    predictions = pd.concat([pd.read_parquet(p) for p in prediction_files],ignore_index=True)
    metrics,reliability = summarize_predictions(predictions)
    with publish_directory(root/"summary") as path:
        predictions.to_parquet(path/"predictions.parquet",index=False)
        metrics.to_csv(path/"metrics.csv",index=False)
        reliability.to_csv(path/"reliability.csv",index=False)
        paired_comparisons(predictions).to_csv(path/"paired_comparisons.csv",index=False)
        stability = pd.concat([pd.read_csv(p).assign(fold=n) for n,p in pattern_files],ignore_index=True)
        stability.to_csv(path/"rule_stability.csv",index=False)
    print(f"Completed {root}",flush=True)
    return root
