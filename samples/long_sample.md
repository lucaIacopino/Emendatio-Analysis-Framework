# Energy-Aware Training of Neural Networks

## Introduction

In the last decade, deep learning has became the dominant approach in many areas of computer science, from computer vision to natural language processing. The growth of model sizes, however, has a direct cost: training a large network requires a important amount of energy, and this energy has both an economic and an environmental impact.

This chapter introduces the problem of energy-aware training. We first describe how energy consumption is measured, then we present the main techniques that reduce it, and finally we discuss the trade-off between accuracy and efficiency. The goal is not to propose a new method, but to give the reader the background needed to understand the experiments of the following chapters.

## Measuring Energy Consumption

Measuring the energy used by a training run is less simple than it looks. Their are two main families of tools: hardware meters, which measure the power drawn by the whole machine, and software estimators, which read the counters exposed by the processor and the graphics card. Hardware meters are precise but expensive and difficult to deploy on shared clusters, while software estimators are cheap and easy to use, but their readings depend on the accuracy of the counters which are be provided by the vendor. In this work we use a software estimator, because our experiments run on a shared machine where no external meter can be installed, and because the same tool is available on every node of the cluster, which makes the measurements of different runs directly comparable. To reduce the noise, every configuration is repeated five times and we report the mean and the standard deviation of the energy, together with the training time and the final accuracy of the model. The datas collected in this way are stored in a seperate file for each run, so that the analysis can be repeated without training the models again. Each file also records the date, the hardware configuration and the version of the software used, because a measurement without this information cannot be compared with the measurements of other runs.

The unit of measure is the kilowatt-hour. To make the numbers easier to interpret, we also convert them into an estimate of the emitted carbon dioxide, using the average carbon intensity of the electricity grid of the country where the experiments were run.

## Techniques for Efficient Training

Several techniques can reduce the energy required by training without changing the architecture of the model. The most common ones are listed below:

1. Mixed-precision arithmetic, which stores some of the values in 16-bit format instead of 32-bit.
2. Early stopping, which ends the training as soon as the validation loss stops improving.
3. Pruning, which removes the the weights that contribute least to the output.
4. Knowledge distillation, which trains a smaller model to imitate a larger one.

Mixed precision is the simplest technique to adopt, because modern frameworks support it with a single option. A typical configuration looks like this:

```python
trainer = Trainer(
    model=model,
    precision="16-mixed",
    max_epochs=50,
)
```

Pruning and distillation, on the other hand, produce a model with less parameters, which is cheaper not only to train but also to use. Their main drawback is that they can effect the accuracy of the model, especially when they are applied too aggressively.

## Accuracy and Efficiency

The relation between accuracy and energy is not linear. In the first epochs, every additional unit of energy brings a large improvement of the accuracy; later, the same amount of energy brings only a small gain. This is the reason why early stopping is so effective: it avoids the last part of the training, where the model consumes most of the energy but improves very little.

Despite of this, many published works report only the final accuracy, without any information on the cost needed to obtain it. We believe that a fair comparision between two models should always include both values, because a model that is slightly less accurate but much more simpler to train may be the better choice in practice.

In our preliminary experiments, the results was consistent with this view. Lower energy consumption therefore increases the carbon footprint of the training process, which is the main motivation of this work.

## Reproducibility

Every experiment described in this thesis can be repeated. The code, the configuration files and the raw measurements are published together, and each run records the exact version of the software that produced it. A reader who wants to verify a result should recieve, for every table, the list of runs from which it was computed.

Reproducibility also has a practical side. When a measurement looks wrong, the first step is to repeat it: if the new value is different, the problem is in the measurement setup; if it is the same, the problem is in its interpretation. Without a careful record of every run, it is easy to loose track of which configuration produced which number.

## Structure of the Thesis

The rest of the thesis is organised as follows. Chapter 2 reviews the related work on efficient training and on energy measurement. Chapter 3 describes the experimental setup in detail, including the hardware, the datasets and the models. Chapter 4 presents the results, and Chapter 5 discusses their limitations and outlines possible directions for future work. Each chapter has it's own summary at the end, so that a reader interested in a single topic can skip the others.
