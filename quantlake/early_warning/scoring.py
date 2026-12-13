"""Probability calibration, chronological alert budgets and paired comparisons."""
import numpy as np
import pandas as pd
from scipy.special import expit, logit
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

from .panel import SYMBOLS


def calibrate_and_score(panel,y,indices,scores,variant,fold,seed):
    records, settings = [], []
    test, cal = indices["test"],indices["calibrate"]
    for coin,symbol in enumerate(SYMBOLS):
        raw_cal = scores["calibrate"][:,coin]
        raw_test = scores["test"][:,coin]
        if any(not np.isfinite(p).all() or (p<0).any() or (p>1).any() for p in (raw_cal,raw_test)):
            raise ValueError(f"Invalid probabilities for {symbol} in {variant}")
        def log_odds(p):
            return logit(np.clip(p,1e-6,1-1e-6)).reshape(-1,1)
        slope,offset,method = 1.,0.,"identity"
        if variant!="prevalence" and np.unique(y[cal,coin]).size==2:
            model = LogisticRegression(C=1,max_iter=500).fit(log_odds(raw_cal),y[cal,coin])
            slope,offset,method = float(model.coef_[0,0]),float(model.intercept_[0]),"sigmoid"
        def apply(p):
            return expit(slope*log_odds(p).ravel()+offset) if method=="sigmoid" else p.copy()
        calibrated = apply(raw_test)
        # Set the alert threshold before seeing any test scores. Enforce the cap in arrival order.
        threshold = float(np.quantile(apply(raw_cal),1-10/168,method="higher"))
        frame = pd.DataFrame(dict(symbol=symbol,hour=panel.hours[test],decision_ts=panel.decisions[test],
                                  target_start=panel.starts[test],target_end=panel.ends[test],
                                  actual_variance=panel.actual[test,coin],event=y[test,coin].astype(int),
                                  raw_probability=raw_test,probability=calibrated))
        frame["week"] = frame.decision_ts.dt.to_period("W-SUN").dt.start_time
        candidate = frame.probability>=threshold
        frame["alert"] = candidate & (candidate.groupby(frame.week).cumsum()<=10)
        frame = frame.assign(variant=variant,fold=fold,seed=seed)
        records.append(frame)
        settings.append(dict(symbol=symbol,method=method,slope=slope,intercept=offset,alert_threshold=threshold,
                             calibration_hours=len(cal),calibration_events=int(y[cal,coin].sum())))
    return pd.concat(records,ignore_index=True),pd.DataFrame(settings)


def summarize_predictions(predictions):
    keys = ["fold","seed","variant","symbol"]
    metrics, reliability = [], []
    def measures(frame):
        y = frame.event.to_numpy()
        p = frame.probability.to_numpy()
        alerts, hits = int(frame.alert.sum()), int((frame.alert & (frame.event==1)).sum())
        events = int(y.sum())
        return dict(hours=len(y),events=events,base_rate=y.mean(),alerts=alerts,correct_alerts=hits,
                    false_alerts=alerts-hits,missed_events=events-hits,
                    precision=hits/alerts if alerts else np.nan,recall=hits/events if events else np.nan,
                    average_precision=average_precision_score(y,p) if events else np.nan,
                    brier=np.mean((y-p)**2),raw_brier=np.mean((y-frame.raw_probability)**2))
    for parts,frame in predictions.groupby(keys,sort=False):
        info = dict(zip(keys,parts))
        metrics.append(dict(**info,period="full fold",week=pd.NaT,**measures(frame)))
        for week,group in frame.groupby("week"):
            metrics.append(dict(**info,period="week",week=week,**measures(group)))
        for column in ("raw_probability","probability"):
            buckets = np.minimum((frame[column]*10).astype(int),9)
            for bucket,group in frame.groupby(buckets):
                reliability.append(dict(**info,score=column,lower=bucket/10,upper=(bucket+1)/10,
                                        hours=len(group),mean_prediction=group[column].mean(),
                                        observed_frequency=group.event.mean()))
    return pd.DataFrame(metrics),pd.DataFrame(reliability)


def paired_comparisons(predictions):
    # Compare identical hours and coins. Average seed losses before resampling whole UTC weeks.
    scores = predictions.assign(loss=(predictions.probability-predictions.event)**2)
    panel = scores.groupby(["week","decision_ts","symbol","variant"]).loss.mean().unstack("variant")
    pairs = [("lightgbm-own-rules","lightgbm-own"),("lightgbm-all-rules","lightgbm-all"),
             ("tcn-own_btc-rules","tcn-own-rules"),("tcn-all-rules","tcn-own_btc-rules"),
             ("tcn-all-rules","lightgbm-all-rules"),("gnn-all-rules","tcn-all-rules")]
    rows = []
    for model,reference in pairs:
        if model not in panel or reference not in panel:
            continue
        diff = (panel[model]-panel[reference]).dropna()
        weekly = diff.groupby(level="week").mean().to_numpy()
        low,high = np.nan,np.nan
        if len(weekly)>=8:
            rng = np.random.default_rng(42)
            draws = rng.choice(weekly,size=(2000,len(weekly)),replace=True).mean(axis=1)
            low,high = np.quantile(draws,[.025,.975])
        rows.append(dict(model=model,reference=reference,paired_coin_hours=len(diff),weeks=len(weekly),
                         mean_weekly_brier_difference=weekly.mean(),lower_95=low,upper_95=high))
    return pd.DataFrame(rows)
