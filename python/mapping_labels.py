# gunakan lowercase
attack_labels = set(['brute_force','ddos','dos','dos-attack','ddos','portscan','botnet','attack'])  # perlu disesuaikan
normal_labels = set(['normal','benign','benign-traffic','benign'])
label_norm = str(label).lower()
if label_norm in attack_labels:
    ...
elif label_norm in normal_labels and in_attack:
    ...
