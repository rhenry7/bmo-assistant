# Run after Step 1 (--generate_clips): plays 3 of the generated "Hey BMO" clips.
# They should say "hey BEE-mo", not "hey B-M-O".
import glob, random
from IPython.display import Audio, display
clips = glob.glob("my_custom_model/hey_bmo/positive_train/*.wav") or glob.glob("my_custom_model/**/*.wav", recursive=True)
print(len(clips), "clips")
for c in random.sample(clips, min(3, len(clips))):
    print(c); display(Audio(c))
