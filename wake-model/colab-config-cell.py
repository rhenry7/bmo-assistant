# Paste this into openWakeWord's automatic_model_training notebook, REPLACING the
# cell under "Define Training Configuration" that starts with
# config["target_phrase"] = ["hey sebastian"]. (Values: wake-model/hey_bmo.yml.)
config["model_name"] = "hey_bmo"
config["target_phrase"] = ["hey beemo", "hey bee mo", "hey beemoh", "hi beemo", "okay beemo"]
config["custom_negative_phrases"] = [
    "hey demo", "hey nemo", "hey memo", "hey emo", "hey mo", "hey bo", "hey bob", "hey bro",
    "hey beam", "hey bean", "hey beetle", "hey beto", "hey primo", "hey gizmo", "hey elmo",
    "hey bingo", "hey ben", "hey me", "hey you", "hey there", "hey everybody", "hey google",
    "hey siri", "alexa", "be more careful", "maybe more", "bee movie", "beam me up", "BMW",
    "B and O", "they beat him", "hey can you pass me the remote", "what's the weather",
    "when is the next G train", "what was the score of the game",
]
config["n_samples"] = 5000
config["n_samples_val"] = 1000
config["steps"] = 20000
config["target_accuracy"] = 0.7
config["target_recall"] = 0.5
config["target_false_positives_per_hour"] = 0.2
config["background_paths"] = ["./audioset_16k", "./fma"]
config["false_positive_validation_data_path"] = "validation_set_features.npy"
config["feature_data_files"] = {"ACAV100M_sample": "openwakeword_features_ACAV100M_2000_hrs_16bit.npy"}

with open("my_model.yaml", "w") as f:
    yaml.dump(config, f)
