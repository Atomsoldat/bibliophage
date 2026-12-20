Database setup sucks, trips over itself when starting with a previously setup database. Fix pls
Nuke Containers and volumes nukes LLM model weights. That is too egregious and should be a separate button

just dev doesn't work for our python server ... 
expects DB connection. How do people handle that?

the hindsight dudes have an embedded postgres with pgvector called pg0
that would get rid of all our containers for the dev environment; wicked!


tauri  application needs to handle  model path for llama.cpp 
works differently for dev / enduser ; respect that

It would be neat, if the frontend code was also prefixed in the tauri application output, the same way postgres and llama.cpp are
