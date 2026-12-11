Remembering the correct invocations for pytest with bits and pieces flying around in  dev dependences and different CPU/GPU architectures is really tedious and I honestly can't be bothered to relearn them every time i have to mess with them. So here's some neat wrappers.


This just runs all tests
```bash
just test 
```

And this is how to execute specific tests we are interested in
```bash
just test tests/test_pdf.py
```
