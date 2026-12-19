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
