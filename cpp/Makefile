# make            Airspy 対応でビルド(libairspy が必要)
# make AIRSPY=0   ファイルの処理だけ
# PREFIX を指定すると、その下の include / lib を使う(conda の環境など)
CXX ?= g++
CXXFLAGS ?= -O3 -march=native -ffast-math -Wall
AIRSPY ?= 1
LIBS = -lfftw3f -lpthread
ifeq ($(AIRSPY),1)
DEFS = -DWITH_AIRSPY
LIBS += -lairspy
endif
ifdef PREFIX
INC = -I$(PREFIX)/include
LIB = -L$(PREFIX)/lib -Wl,-rpath,$(PREFIX)/lib
endif

oneseg_rx: src/main.cpp $(wildcard src/*.hpp src/*.h)
	$(CXX) -std=c++17 $(CXXFLAGS) $(DEFS) $(INC) -o $@ $< $(LIB) $(LIBS)

clean:
	rm -f oneseg_rx
.PHONY: clean
