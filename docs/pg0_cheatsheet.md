```
./bin/pg0 start
./bin/pg0 start --name bibliophage --data-dir ./databases
./bin/pg0 stop
./bin/pg0 logs

./bin/pg0 psql -c "CREATE EXTENSION IF NOT EXISTS vector;"

./bin/pg0 list
./bin/pg0 info --name default
./bin/pg0 drop --name default
```

## Quirks
Versions below 0.18.1 arbitrarily pick the first unpacked binary dir under `~/.pg0/installation`. That leads to weirdness, e.g. when a downgraded pg0 picks a wrong installation dir that does not have pg_vector installed, for example. Relevant, because we had to downgrade temporarily 20261225
