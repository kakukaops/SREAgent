package main

import (
	"context"
	"encoding/json"
	"fmt"
	"github.com/ccfos/nightingale/v6/models"
	"github.com/ccfos/nightingale/v6/router"
	"net/http/httptest"
	"os"
)

func main() {
	user := &models.User{Username: os.Args[1]}
	src := router.SREToolSources(nil, user)
	if len(src) != 1 {
		panic("no tool source")
	}
	if os.Args[2] == "report" {
		w := httptest.NewRecorder()
		router.SREInspectionReport(w, httptest.NewRequest("GET", "/", nil), user, os.Args[3])
		fmt.Println(w.Code)
		fmt.Print(w.Body.String())
		return
	}
	ctx := context.Background()
	tools, err := src[0].DiscoverTools(ctx)
	if err != nil {
		panic(err)
	}
	for _, tool := range tools {
		if tool.Name != os.Args[2] {
			continue
		}
		var args map[string]interface{}
		if err = json.Unmarshal([]byte(os.Args[3]), &args); err != nil {
			panic(err)
		}
		result, err := src[0].CallTool(ctx, &tool, args)
		if err != nil {
			panic(err)
		}
		fmt.Print(result)
		return
	}
	panic("unknown tool")
}
