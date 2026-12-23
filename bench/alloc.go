package main

import "fmt"

func main() {
	var total int64
	for i := int64(0); i < 200000; i++ {
		s := fmt.Sprintf("item-%d", i)
		total += int64(len(s))
	}
	fmt.Println(total)
}
