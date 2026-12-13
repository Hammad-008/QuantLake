"""Mine ordered two-hour events, freeze them, then measure their behavior in later months."""
from itertools import product

import numpy as np
import pandas as pd

from .panel import SYMBOLS


EVENTS = ("high_volatility", "high_turnover", "selling_pressure", "low_return")
RULES_PER_SOURCE = 2


def counts(mask, outcome):
    n = len(outcome)
    matches = int(mask.sum())
    events = int(outcome.sum())
    hits = int(outcome[mask].sum())
    rate = events/n
    confidence = hits/matches if matches else np.nan
    return dict(hours=n, matches=matches, hits=hits, events=events, support=hits/n,
                confidence=confidence, base_rate=rate, lift=confidence/rate if rate else np.nan)


def event_flags(values, thresholds):
    above = values >= thresholds
    above[:,:,2:] = values[:,:,2:] <= thresholds[:,2:]
    above[:,:,2] &= values[:,:,2] < 0
    return above


def mine(panel, indices):
    train = indices["train"]
    # Event definitions use the current coin's training distribution at both positions.
    current = panel.context[:,:,[0,3,5,6]]
    previous = panel.context[:,:,7:11]
    thresholds = np.stack([np.quantile(current[train,:,i],q,axis=0)
                           for i,q in enumerate((.8,.8,.2,.2))],axis=1)
    now, prior = event_flags(current,thresholds),event_flags(previous,thresholds)
    limits = np.quantile(panel.actual[train],.8,axis=0)
    labels = (panel.actual>=limits).astype("float32")
    features = np.zeros((len(panel.hours),len(SYMBOLS),len(SYMBOLS),RULES_PER_SOURCE),dtype="float32")
    candidates, stability = [], []
    minimum = max(20,int(np.ceil(.03*len(train))))
    test = indices["test"]
    months = np.asarray(panel.decisions[test].strftime("%Y-%m"))
    periods = [("test",test)] + [(m,test[months==m]) for m in np.unique(months)]
    for target,target_name in enumerate(SYMBOLS):
        outcome = labels[:,target]
        for source,source_name in enumerate(SYMBOLS):
            ranking = []
            for a,b in product(range(len(EVENTS)),repeat=2):
                matched = prior[train,source,a] & now[train,target,b]
                stats = counts(matched,outcome[train])
                rule = dict(target=target_name,first_coin=source_name,first_event=EVENTS[a],
                            second_coin=target_name,second_event=EVENTS[b])
                record = dict(**rule,**stats,feature_slot=None)
                candidates.append(record)
                if stats["matches"]>=minimum and np.isfinite(stats["lift"]) and stats["lift"]>1:
                    ranking.append((a,b,record))
            ranking.sort(key=lambda r: (-r[2]["lift"],-r[2]["matches"],r[0],r[1]))
            for slot,(a,b,rule) in enumerate(ranking[:RULES_PER_SOURCE]):
                rule["feature_slot"] = slot
                forward = prior[:,source,a] & now[:,target,b]
                reverse = prior[:,target,b] & now[:,source,a]
                features[:,target,source,slot] = forward
                for period,index in periods:
                    for direction,mask in (("selected",forward),("reverse",reverse)):
                        stability.append(dict(target=target_name,first_coin=source_name,first_event=EVENTS[a],
                                              second_coin=target_name,second_event=EVENTS[b],
                                              direction=direction,period=period,**counts(mask[index],outcome[index])))
    threshold_frame = pd.DataFrame(thresholds,columns=EVENTS,index=pd.Index(SYMBOLS,name="symbol"))
    threshold_frame["future_variance"] = limits
    columns = ["target","first_coin","first_event","second_coin","second_event","direction","period",
               "hours","matches","hits","events","support","confidence","base_rate","lift"]
    return labels,features,threshold_frame,pd.DataFrame(candidates),pd.DataFrame(stability,columns=columns)
