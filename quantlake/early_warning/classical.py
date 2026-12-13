"""Train coin-specific baselines and boosted trees on the same eligible timestamps as the networks."""
import numpy as np
from lightgbm import LGBMClassifier, early_stopping, log_evaluation
from sklearn.linear_model import LogisticRegression

from .neural import peer_mask
from .panel import SYMBOLS


def train_classical(name,scope,use_rules,arrays,y,indices):
    minute,context,rules = arrays
    train,tune = indices["train"],indices["tune"]
    scores = {part:np.zeros((len(indices[part]),len(SYMBOLS))) for part in ("calibrate","test")}
    fitted = {}
    for target,symbol in enumerate(SYMBOLS):
        allowed = np.flatnonzero(peer_mask(scope,len(SYMBOLS))[target])
        blocks = [context[:,allowed].reshape(len(y),-1)]
        if name=="lightgbm":
            blocks.append(minute[:,allowed].reshape(len(y),-1))
        if use_rules:
            blocks.append(rules[:,target,allowed].reshape(len(y),-1))
        X = np.ascontiguousarray(np.concatenate(blocks,axis=1))
        if name=="prevalence":
            probability = float(y[train,target].mean())
            fitted[symbol] = probability
            for p,values in scores.items():
                values[:,target] = probability
            continue
        if np.unique(y[train,target]).size<2:
            raise ValueError(f"Training requires both event classes for {symbol}.")
        if name=="logistic":
            model = LogisticRegression(max_iter=1000,C=.5)
            model.fit(X[train],y[train,target])
        else:
            model = LGBMClassifier(n_estimators=300,learning_rate=.035,num_leaves=15,
                                   min_child_samples=40,reg_lambda=2.,max_bin=63,n_jobs=2,
                                   deterministic=True,force_col_wise=True,random_state=42,verbosity=-1)
            model.fit(X[train],y[train,target],eval_set=[(X[tune],y[tune,target])],
                      eval_metric="binary_logloss",callbacks=[early_stopping(20,verbose=False),log_evaluation(0)])
        fitted[symbol] = model
        for part,values in scores.items():
            values[:,target] = model.predict_proba(X[indices[part]])[:,1]
    return scores,fitted
