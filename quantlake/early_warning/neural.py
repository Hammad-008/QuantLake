"""Causal minute encoders and a temporal graph classifier, trained on synchronized coin hours."""
from copy import deepcopy

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F


def historical_graph(hour_returns):
    """Two strongest absolute training-period return correlations per node; row-normalized."""
    correlation = np.abs(np.nan_to_num(np.corrcoef(hour_returns.T)))
    np.fill_diagonal(correlation,0)
    adjacency = np.zeros_like(correlation)
    for node,row in enumerate(correlation):
        neighbors = np.argsort(-row,kind="stable")[:2]
        adjacency[node,neighbors] = row[neighbors]
    return (adjacency/np.maximum(adjacency.sum(axis=1,keepdims=True),1e-8)).astype("float32")


def peer_mask(scope,n):
    if scope=="all":
        return np.ones((n,n),dtype="float32")
    mask = np.eye(n,dtype="float32")
    if scope=="own_btc":
        mask[:,0] = 1
    elif scope!="own":
        raise ValueError(f"Unknown peer scope: {scope}")
    return mask


class CausalBlock(nn.Module):
    def __init__(self,width,dilation):
        super().__init__()
        self.pad = 2*dilation
        self.conv = nn.Conv1d(width,width,3,dilation=dilation)
        self.dropout = nn.Dropout(.1)

    def forward(self,x):
        return x+self.dropout(F.gelu(self.conv(F.pad(x,(self.pad,0)))))


class WarningNet(nn.Module):
    def __init__(self,params,mask,graph):
        super().__init__()
        n,width = len(mask),params["width"]
        self.graph_model = params["model"]=="GNN"
        self.register_buffer("peer_mask",torch.as_tensor(mask))
        self.register_buffer("graph",torch.as_tensor(graph))
        self.encode = nn.Sequential(nn.Conv1d(params["channels"],width,1),
                                    *(CausalBlock(width,d) for d in (1,2,4,8,16)))
        self.coin = nn.Embedding(n,8)
        self.project = nn.Sequential(nn.Linear(2*width+params["context"]+8,width),nn.LayerNorm(width),nn.GELU())
        if self.graph_model:
            self.messages = nn.ModuleList(nn.Linear(2*width,width) for _ in range(2))
            readout_width = 2*width
        else:
            readout_width = (n+1)*width
        self.head = nn.Sequential(nn.Linear(readout_width+n*params["slots"],width),
                                  nn.GELU(),nn.Dropout(.15),nn.Linear(width,1))

    def forward(self,minute,context,patterns):
        batch,n,channels,steps = minute.shape
        seq = self.encode(minute.reshape(batch*n,channels,steps))
        encoded = torch.cat([seq[:,:,-1],seq.mean(dim=-1)],dim=-1).reshape(batch,n,-1)
        identity = self.coin.weight.unsqueeze(0).expand(batch,-1,-1)
        node = self.project(torch.cat([encoded,context,identity],dim=-1))
        if self.graph_model:
            mixed = node
            for layer in self.messages:
                neighbors = torch.matmul(self.graph,mixed)
                mixed = mixed+F.gelu(layer(torch.cat([mixed,neighbors],dim=-1)))
        else:
            mixed = (node[:,None,:,:]*self.peer_mask[None,:,:,None]).flatten(2)
        rules = (patterns*self.peer_mask[None,:,:,None]).flatten(2)
        return self.head(torch.cat([node,mixed,rules],dim=-1)).squeeze(-1)


def train_net(name,scope,arrays,y,indices,graph,seed,device,epochs):
    torch.manual_seed(seed)
    if device.type=="cuda":
        torch.cuda.manual_seed_all(seed)
    tensors = [torch.from_numpy(np.ascontiguousarray(a)) for a in arrays]
    target = torch.from_numpy(y)
    params = dict(model=name,width=24,channels=arrays[0].shape[2],
                  context=arrays[1].shape[-1],slots=arrays[2].shape[-1])
    mask = peer_mask(scope,y.shape[1])
    net = WarningNet(params,mask,graph).to(device)
    optimizer = torch.optim.AdamW(net.parameters(),lr=.001,weight_decay=.001)
    rng = np.random.default_rng(seed)

    def batches(index):
        for start in range(0,len(index),32):
            yield index[start:start+32]

    def logits(index):
        net.eval()
        with torch.no_grad():
            return torch.cat([net(*(x[batch].to(device) for x in tensors)).cpu()
                              for batch in batches(index)])

    best_loss, best_epoch, best_state = np.inf,0,None
    for epoch in range(1,epochs+1):
        net.train()
        for batch in batches(rng.permutation(indices["train"])):
            optimizer.zero_grad(set_to_none=True)
            pred = net(*(x[batch].to(device) for x in tensors))
            loss = F.binary_cross_entropy_with_logits(pred,target[batch].to(device))
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(),1.)
            optimizer.step()
        tune = indices["tune"]
        valid = F.binary_cross_entropy_with_logits(logits(tune),target[tune]).item()
        if valid < best_loss-1e-5:
            best_loss,best_epoch = valid,epoch
            best_state = deepcopy({k:v.detach().cpu() for k,v in net.state_dict().items()})
        if epoch-best_epoch >= 5:
            break
    if best_state is None:
        raise ValueError("Training produced no finite validation loss.")
    net.load_state_dict(best_state)
    scores = {part:torch.sigmoid(logits(indices[part])).numpy() for part in ("calibrate","test")}
    checkpoint = dict(parameters=params,state_dict=best_state,scope=scope,seed=seed,
                      best_epoch=best_epoch,validation_loss=best_loss)
    return scores,checkpoint
